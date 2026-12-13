from __future__ import annotations

import logging
import re
import threading
import time
from collections import deque
from typing import Any, Callable

import requests

from app.config import Settings
from app.errors import (
    RateLimitedError,
    RouterAuthFailedError,
    RouterBusyError,
    RouterBusyLockError,
    RouterError,
    RouterNotSupportedError,
    RouterSessionError,
    RouterTimeoutError,
    RouterUnreachableError,
    RouterUpstreamError,
)
from app.schemas import (
    BandsResponse,
    BasicInfoResponse,
    BestPositionResponse,
    CellsResponse,
    ControlResponse,
    DataLimitResponse,
    DeviceInfoResponse,
    DhcpFeatureSwitchResponse,
    DhcpResponse,
    DialupConnectionResponse,
    DialupProfileResponse,
    DialupProfilesResponse,
    HostResponse,
    HostsResponse,
    NetworkStatusResponse,
    SendSmsResponse,
    SetBandsResponse,
    SignalResponse,
    SimStatusResponse,
    SmsActionResponse,
    SmsListResponse,
    SmsMessageResponse,
    StaticArpResponse,
    TimeResponse,
    TrafficResponse,
    UpdateStatusResponse,
    WlanInfoResponse,
    WlanNetworkResponse,
    WlanRadioResponse,
    _parse_float_unit,
    _parse_int,
)
from app.session import ProxiedSession

_LOGGER = logging.getLogger(__name__)

# huawei-lte-api exceptions (imported lazily-safe: module is a hard dependency)
from huawei_lte_api.enums.client import ResponseEnum  # noqa: E402
from huawei_lte_api.enums.device import ControlModeEnum  # noqa: E402
from huawei_lte_api.enums.net import LTEBandEnum, NetworkModeEnum  # noqa: E402
from huawei_lte_api.enums.sms import BoxTypeEnum  # noqa: E402
from huawei_lte_api.exceptions import (  # noqa: E402
    LoginErrorAlreadyLoginException,
    LoginErrorInvalidCredentialsException,
    ResponseErrorException,
    ResponseErrorLoginCsrfException,
    ResponseErrorLoginRequiredException,
    ResponseErrorNotSupportedException,
    ResponseErrorSystemBusyException,
    ResponseErrorWrongSessionToken,
)

_SESSION_ERRORS = (
    ResponseErrorLoginRequiredException,
    ResponseErrorLoginCsrfException,
    ResponseErrorWrongSessionToken,
    LoginErrorAlreadyLoginException,
)

LTE_ALL_MASK = int(LTEBandEnum.ALL)

_NETWORK_MODE_BY_VALUE = {m.value: m for m in NetworkModeEnum}
_NETWORK_MODE_BY_NAME = {
    "auto": NetworkModeEnum.MODE_AUTO,
    "2g_only": NetworkModeEnum.MODE_2G_ONLY,
    "3g_only": NetworkModeEnum.MODE_3G_ONLY,
    "3g_2g_auto": NetworkModeEnum.MODE_3G_2G_AUTO,
    "4g_only": NetworkModeEnum.MODE_4G_ONLY,
    "4g_2g_auto": NetworkModeEnum.MODE_4G_2G_AUTO,
    "4g_3g_auto": NetworkModeEnum.MODE_4G_3G_AUTO,
}
_NETWORK_MODE_NAME_BY_VALUE = {v.value: k for k, v in _NETWORK_MODE_BY_NAME.items()}


def bands_to_mask(bands: list[int]) -> int:
    """LTE band numbers -> bitmask, band N contributes 2**(N-1)."""
    mask = 0
    for band in bands:
        mask |= 1 << (band - 1)
    return mask


def mask_to_bands(mask: int) -> list[int]:
    bands: list[int] = []
    band = 1
    remaining = mask
    while remaining:
        if remaining & 1:
            bands.append(band)
        remaining >>= 1
        band += 1
    return bands


def _parse_hex_mask(value: object) -> int:
    if isinstance(value, int):
        return value
    return int(str(value).strip(), 16)


def _mode_name(raw_value: object) -> str:
    value = str(raw_value)
    return _NETWORK_MODE_NAME_BY_VALUE.get(value, f"mode_{value}")


def _bool_str(value: object) -> bool | None:
    if value is None:
        return None
    return str(value).strip() in ("1", "true", "True")


def _entries(container: Any, *keys: str) -> list[dict]:
    """Normalize Huawei's dict-or-list single/plural XML shapes to a list."""
    cur = container
    for key in keys:
        if not isinstance(cur, dict):
            return []
        cur = cur.get(key)
    if cur is None:
        return []
    if isinstance(cur, dict):
        return [cur]
    if isinstance(cur, list):
        return [e for e in cur if isinstance(e, dict)]
    return []


def _split_entries(raw: Any) -> list[str]:
    if not raw:
        return []
    return [part.strip() for part in str(raw).split(";") if part.strip()]


def _supported_lte_bands(net_mode_list: dict) -> list[int] | None:
    """Parse names like 'LTE BC1/LTE BC3/...' from net/net-mode-list."""
    try:
        entries = net_mode_list["LTEBandList"]["LTEBand"]
        for entry in entries:
            if str(entry.get("Value", "")).lower() == f"{LTE_ALL_MASK:x}":
                continue  # the 'All bands' row
            bands = [int(n) for n in re.findall(r"BC(\d+)", str(entry.get("Name", "")))]
            if bands:
                return sorted(set(bands))
    except (KeyError, TypeError, ValueError):
        pass
    return None


class _LiveHandle:
    """Owns one ProxiedSession + Connection + Client triple.

    Connection.close() logs out but deliberately does not close a custom
    requests_session, so this handle closes both, in order.
    """

    def __init__(self, settings: Settings) -> None:
        self._settings = settings
        self._session: ProxiedSession | None = None
        self._connection: Any = None

    def __enter__(self) -> Any:
        from huawei_lte_api.Client import Client
        from huawei_lte_api.Connection import Connection

        self._session = ProxiedSession(self._settings.proxy_url)
        try:
            self._connection = Connection(
                self._settings.router_url,
                username=self._settings.router_username,
                password=self._settings.router_password.get_secret_value(),
                timeout=self._settings.router_timeout_seconds,
                requests_session=self._session,
            )
        except Exception:
            self._session.close()
            self._session = None
            raise
        return Client(self._connection)

    def __exit__(self, exc_type: Any, exc_value: Any, traceback: Any) -> None:
        try:
            if self._connection is not None:
                self._connection.close()
        except Exception:
            _LOGGER.warning("error closing router connection", exc_info=True)
        finally:
            if self._session is not None:
                self._session.close()
                self._session = None
            self._connection = None


ClientFactory = Callable[[Settings], Any]


class SmsRateLimiter:
    """Sliding-window limiter for SMS sends, keyed by principal name."""

    def __init__(self, max_sends: int, window_seconds: float) -> None:
        self._max = max_sends
        self._window = window_seconds
        self._hits: dict[str, deque[float]] = {}
        self._lock = threading.Lock()

    def check_and_record(self, principal: str) -> None:
        now = time.monotonic()
        with self._lock:
            hits = self._hits.setdefault(principal, deque())
            while hits and hits[0] <= now - self._window:
                hits.popleft()
            if len(hits) >= self._max:
                raise RateLimitedError(
                    f"limit of {self._max} SMS per {self._window:.0f}s exceeded for principal {principal!r}"
                )
            hits.append(now)


class RouterService:
    """Serializes all access to the single router behind the SOCKS tunnel.

    A huawei-lte-api Connection is stateful (CSRF token list, session cookies,
    login state) and not thread-safe, and the router allows effectively one
    admin session. Every operation therefore runs under one lock on one
    lazily-created, reused connection. Session-type errors invalidate the
    connection and (for idempotent reads only) retry once with a fresh login.
    """

    def __init__(self, settings: Settings, client_factory: ClientFactory | None = None) -> None:
        self._settings = settings
        self._factory: ClientFactory = client_factory or (lambda s: _LiveHandle(s))
        self._lock = threading.Lock()
        self._handle: Any = None
        self._client: Any = None
        self._ready_cached: bool = False
        self._ready_checked_at: float = 0.0
        self.sms_limiter = SmsRateLimiter(settings.sms_rate_limit_max, settings.sms_rate_limit_window_seconds)

    # -- connection lifecycle (call with lock held) --------------------------

    def _ensure_client(self) -> Any:
        if self._client is None:
            self._handle = self._factory(self._settings)
            self._client = self._handle.__enter__()
        return self._client

    def _invalidate(self) -> None:
        if self._handle is not None:
            try:
                self._handle.__exit__(None, None, None)
            except Exception:
                _LOGGER.warning("error closing stale router connection", exc_info=True)
            finally:
                self._handle = None
                self._client = None

    def close(self) -> None:
        with self._lock:
            self._invalidate()

    # -- error translation ----------------------------------------------------

    @staticmethod
    def _translate(exc: Exception, *, invalidate: bool = False) -> RouterError:
        if isinstance(exc, requests.exceptions.Timeout):
            return RouterTimeoutError(f"router request timed out: {exc}")
        if isinstance(exc, (requests.exceptions.ConnectionError, requests.exceptions.RequestException)):
            return RouterUnreachableError(f"router unreachable via proxy: {exc}")
        if isinstance(exc, LoginErrorInvalidCredentialsException):
            return RouterAuthFailedError("router rejected credentials (check ROUTER_PASSWORD)", huawei_code=exc.code)
        if isinstance(exc, ResponseErrorSystemBusyException):
            return RouterBusyError("router reports system busy", huawei_code=exc.code)
        if isinstance(exc, ResponseErrorNotSupportedException):
            return RouterNotSupportedError("operation not supported by this device", huawei_code=exc.code)
        if isinstance(exc, _SESSION_ERRORS):
            return RouterSessionError(str(exc) or "router session error", huawei_code=getattr(exc, "code", None))
        if isinstance(exc, ResponseErrorException):
            return RouterUpstreamError(str(exc) or "router returned an error", huawei_code=exc.code)
        return RouterUpstreamError(f"unexpected router error: {exc!r}")

    # -- serialized execution -------------------------------------------------

    def _execute(self, name: str, fn: Callable[[Any], Any], *, retryable: bool) -> Any:
        if not self._lock.acquire(timeout=self._settings.lock_timeout_seconds):
            raise RouterBusyLockError(
                f"router is busy with another operation (>{self._settings.lock_timeout_seconds:.0f}s)"
            )
        try:
            attempts_remain = 1 if retryable else 0
            while True:
                try:
                    client = self._ensure_client()
                    started = time.monotonic()
                    result = fn(client)
                    _LOGGER.debug("router op %s ok in %.2fs", name, time.monotonic() - started)
                    return result
                except _SESSION_ERRORS as exc:
                    self._invalidate()
                    if attempts_remain > 0:
                        attempts_remain -= 1
                        _LOGGER.warning("router op %s hit session error, retrying with fresh login", name)
                        continue
                    raise RouterSessionError(str(exc) or "router session error", huawei_code=exc.code) from exc
                except RouterError:
                    raise
                except Exception as exc:
                    if isinstance(exc, (requests.exceptions.Timeout, requests.exceptions.ConnectionError)):
                        self._invalidate()
                    translated = self._translate(exc)
                    _LOGGER.warning("router op %s failed: %s", name, translated.message)
                    raise translated from exc
        finally:
            self._lock.release()

    # -- readiness ------------------------------------------------------------

    def ready(self) -> bool:
        now = time.monotonic()
        if now - self._ready_checked_at < self._settings.ready_probe_interval_seconds:
            return self._ready_cached
        try:
            self._execute("ready-probe", lambda c: c.device.signal(), retryable=True)
            reachable = True
        except Exception:
            reachable = False
        self._ready_cached = reachable
        self._ready_checked_at = now
        return reachable

    # -- reads ----------------------------------------------------------------

    def get_signal(self) -> SignalResponse:
        def op(client: Any) -> SignalResponse:
            raw = client.device.signal()
            return SignalResponse(
                rsrp_dbm=_parse_float_unit(raw.get("rsrp")),
                rsrq_db=_parse_float_unit(raw.get("rsrq")),
                rssi_dbm=_parse_float_unit(raw.get("rssi")),
                sinr_db=_parse_float_unit(raw.get("sinr")),
                band=raw.get("band"),
                band_info=raw.get("bandInfo"),
                cell_id=raw.get("cell_id"),
                tac=raw.get("tac"),
                plmn=raw.get("plmn"),
                mode=raw.get("mode"),
                carrier_aggregation_bands=raw.get("band"),
                pci=_parse_int(raw.get("pci")),
                sc=_parse_int(raw.get("sc")),
                rscp_dbm=_parse_float_unit(raw.get("rscp")),
                ecio_db=_parse_float_unit(raw.get("ecio")),
                ul_bandwidth=raw.get("ulbandwidth"),
                dl_bandwidth=raw.get("dlbandwidth"),
                txpower=raw.get("txpower"),
                tdd=raw.get("tdd"),
                ul_mcs=raw.get("ul_mcs"),
                dl_mcs=raw.get("dl_mcs"),
                earfcn=raw.get("earfcn"),
                rrc_status=raw.get("rrc_status"),
                lac=raw.get("lac"),
                nei_cell_id=raw.get("nei_cellid"),
                ims=raw.get("ims"),
                qci=raw.get("qci"),
                ncgi=raw.get("ncgi"),
                lte_ul_freq=_parse_int(raw.get("lteulfreq")),
                lte_dl_freq=_parse_int(raw.get("ltedlfreq")),
                ul_frequency=raw.get("ulfrequency"),
                dl_frequency=raw.get("dlfrequency"),
                transmode=raw.get("transmode"),
                enodeb_id=raw.get("enodeb_id"),
                cqi0=_parse_int(raw.get("cqi0")),
                cqi1=_parse_int(raw.get("cqi1")),
                scc_pci=_parse_int(raw.get("scc_pci")),
                nr_ul_bandwidth=raw.get("nrulbandwidth"),
                nr_dl_bandwidth=raw.get("nrdlbandwidth"),
                nr_ul_mcs=raw.get("nrulmcs"),
                nr_dl_mcs=raw.get("nrdlmcs"),
                nr_txpower=raw.get("nrtxpower"),
                nr_earfcn=raw.get("nrearfcn"),
                nr_sinr_db=_parse_float_unit(raw.get("nrsinr")),
                nr_rsrp_dbm=_parse_float_unit(raw.get("nrrsrp")),
                nr_rssi_dbm=_parse_float_unit(raw.get("nrrssi")),
                nr_rsrq_db=_parse_float_unit(raw.get("nrrsrq")),
                nr_bler=raw.get("nrbler"),
                nr_cqi0=_parse_int(raw.get("nrcqi0")),
                nr_cqi1=_parse_int(raw.get("nrcqi1")),
            )

        return self._execute("device.signal", op, retryable=True)

    def get_device_info(self, *, include_identifiers: bool) -> DeviceInfoResponse:
        def op(client: Any) -> DeviceInfoResponse:
            raw = client.device.information()
            info = DeviceInfoResponse(
                device_name=raw.get("DeviceName"),
                manufacturer=raw.get("Manufacturer"),
                hardware_version=raw.get("HardwareVersion"),
                software_version=raw.get("SoftwareVersion"),
                webui_version=raw.get("WebUIVersion"),
                classify=raw.get("Classify"),
                support_mode=raw.get("supportmode"),
                work_mode=raw.get("workmode"),
                uptime_seconds=_parse_int(raw.get("uptime")),
                parameter_version=raw.get("ParameterVersion"),
                ini_version=raw.get("iniversion"),
                mccmnc=raw.get("Mccmnc"),
                subnet_mask=raw.get("submask"),
                spread_name_en=raw.get("spreadname_en"),
                spread_name_zh=raw.get("spreadname_zh"),
            )
            if include_identifiers:
                info.serial_number = raw.get("SerialNumber")
                info.imei = raw.get("Imei")
                info.imsi = raw.get("Imsi")
                info.iccid = raw.get("Iccid")
                info.msisdn = raw.get("Msisdn")
                info.mac_address_1 = raw.get("MacAddress1")
                info.mac_address_2 = raw.get("MacAddress2")
                info.wan_ip_address = raw.get("WanIPAddress")
                info.wan_ipv6_address = raw.get("WanIPv6Address")
                info.wifi_mac_address_1 = raw.get("WifiMacAddrWl0")
                info.wifi_mac_address_2 = raw.get("WifiMacAddrWl1")
                info.imei_svn = raw.get("ImeiSvn")
                try:
                    extra = client.system.deviceinfoex()
                except Exception:
                    extra = {}
                if isinstance(extra, dict):
                    info.friendly_name = extra.get("FriendlyName")
                    info.device_icon_type = extra.get("DeviceIconType")
            return info

        return self._execute("device.information", op, retryable=True)

    def get_network_status(self) -> NetworkStatusResponse:
        def op(client: Any) -> NetworkStatusResponse:
            status = client.monitoring.status()
            plmn = client.net.current_plmn()
            mode = client.net.net_mode()
            register = client.net.register()
            return NetworkStatusResponse(
                connection_status=status.get("ConnectionStatus"),
                service_status=status.get("ServiceStatus"),
                sim_status=status.get("SimStatus"),
                current_network_type=status.get("CurrentNetworkType"),
                roaming_status=status.get("RoamingStatus"),
                wifi_status=status.get("WifiStatus"),
                current_wifi_users=_parse_int(status.get("CurrentWifiUser")),
                signal_strength=_parse_int(status.get("SignalStrength")),
                plmn_numeric=plmn.get("Numeric"),
                plmn_name=plmn.get("FullName") or plmn.get("ShortName"),
                rat=plmn.get("Rat"),
                network_mode=_mode_name(mode.get("NetworkMode", "")),
                wifi_connection_status=status.get("WifiConnectionStatus"),
                signal_icon=_parse_int(status.get("SignalIcon")),
                service_domain=status.get("CurrentServiceDomain"),
                battery_status=status.get("BatteryStatus"),
                battery_level=_parse_int(status.get("BatteryLevel")),
                battery_percent=_parse_int(status.get("BatteryPercent")),
                battery_charger_type=status.get("BatteryChargerType"),
                simlock_status=status.get("simlockStatus"),
                primary_dns=status.get("PrimaryDns"),
                secondary_dns=status.get("SecondaryDns"),
                primary_ipv6_dns=status.get("PrimaryIPv6Dns"),
                secondary_ipv6_dns=status.get("SecondaryIPv6Dns"),
                wifi_frequency=status.get("wififrequence"),
                flymode=status.get("flymode"),
                total_wifi_users=_parse_int(status.get("TotalWifiUser")),
                current_network_type_ex=status.get("CurrentNetworkTypeEx"),
                max_signal=_parse_int(status.get("maxsignal")),
                wifi_indoor_only=status.get("wifiindooronly"),
                cell_roam=status.get("cellroam"),
                classify=status.get("classify"),
                usb_up=status.get("usbup"),
                wifi_switch_status=status.get("wifiswitchstatus"),
                speed_limit_status=status.get("speedLimitStatus"),
                poor_signal_status=status.get("poorSignalStatus"),
                signal_icon_nr=_parse_int(status.get("SignalIconNr")),
                endc_status=status.get("EndcStatus"),
                hvdcp_online=status.get("hvdcp_online"),
                registration_mode=register.get("Mode"),
                registration_plmn=register.get("Plmn"),
                registration_rat=register.get("Rat"),
            )

        return self._execute("network.status", op, retryable=True)

    def get_traffic(self) -> TrafficResponse:
        def op(client: Any) -> TrafficResponse:
            traffic = client.monitoring.traffic_statistics()
            month = client.monitoring.month_statistics()
            return TrafficResponse(
                current_connect_time_seconds=_parse_int(traffic.get("CurrentConnectTime")),
                current_upload_bytes=_parse_int(traffic.get("CurrentUpload")),
                current_download_bytes=_parse_int(traffic.get("CurrentDownload")),
                current_upload_rate_bps=_parse_int(traffic.get("CurrentUploadRate")),
                current_download_rate_bps=_parse_int(traffic.get("CurrentDownloadRate")),
                total_upload_bytes=_parse_int(traffic.get("TotalUpload")),
                total_download_bytes=_parse_int(traffic.get("TotalDownload")),
                total_connect_time_seconds=_parse_int(traffic.get("TotalConnectTime")),
                month_download_bytes=_parse_int(month.get("CurrentMonthDownload")),
                month_upload_bytes=_parse_int(month.get("CurrentMonthUpload")),
                current_day_used_bytes=_parse_int(month.get("CurrentDayUsed")),
                month_duration_seconds=_parse_int(month.get("MonthDuration")),
                month_last_clear_time=month.get("MonthLastClearTime"),
                current_day_duration_seconds=_parse_int(month.get("CurrentDayDuration")),
                show_traffic=traffic.get("showtraffic"),
            )

        return self._execute("monitoring.traffic", op, retryable=True)

    def get_basic_info(self) -> BasicInfoResponse:
        def op(client: Any) -> BasicInfoResponse:
            raw = client.device.basic_information()
            boot = client.device.boot_time()
            return BasicInfoResponse(
                classify=raw.get("classify"),
                multimode=raw.get("multimode"),
                device_name=raw.get("devicename"),
                spread_name_en=raw.get("spreadname_en"),
                spread_name_zh=raw.get("spreadname_zh"),
                sim_save_pin_enable=_bool_str(raw.get("sim_save_pin_enable")),
                boot_time=boot.get("boot_time") if isinstance(boot, dict) else None,
            )

        return self._execute("device.basic_information", op, retryable=True)

    def get_cells(self) -> CellsResponse:
        def op(client: Any) -> CellsResponse:
            cell = client.net.cell_info()
            nbr = client.device.nbr_cell_info()
            sec = client.device.sec_cell_info()
            return CellsResponse(
                serving_cell_id=cell.get("cellinfo"),
                lac=cell.get("lac"),
                neighbor_lte=_split_entries(nbr.get("nbrcell_ltelist")),
                neighbor_nr=_split_entries(nbr.get("nbrcell_nrlist")),
                secondary_lte=_split_entries(sec.get("lteseccell_list")),
                secondary_nr=_split_entries(sec.get("nrseccell_list")),
            )

        return self._execute("device.cells", op, retryable=True)

    def get_best_position(self) -> BestPositionResponse:
        def op(client: Any) -> BestPositionResponse:
            status = client.monitoring.best_position_status()
            remind = client.monitoring.best_signal_position_remind()
            result = client.monitoring.best_position_result()
            result_v2 = client.monitoring.best_position_result_v2()
            return BestPositionResponse(
                func_status=status.get("funcStatus"),
                remind_best_signal=remind.get("bestSignalPositionRemind"),
                remind_poor_signal=remind.get("poorSignalStatusRemind"),
                result=result if isinstance(result, dict) else {},
                result_v2=result_v2 if isinstance(result_v2, dict) else {},
            )

        return self._execute("monitoring.best_position", op, retryable=True)

    def get_data_limit(self) -> DataLimitResponse:
        def op(client: Any) -> DataLimitResponse:
            raw = client.monitoring.start_date()
            return DataLimitResponse(
                start_day=_parse_int(raw.get("StartDay")),
                data_limit=raw.get("DataLimit"),
                data_limit_awoke=raw.get("DataLimitAwoke"),
                month_threshold_percent=_parse_int(raw.get("MonthThreshold")),
                day_threshold_percent=_parse_int(raw.get("DayThreshold")),
                set_month_data=raw.get("SetMonthData"),
                traffic_max_limit=raw.get("trafficmaxlimit"),
                turnoff_data_enable=raw.get("turnoffdataenable"),
                turnoff_data_switch=raw.get("turnoffdataswitch"),
                turnoff_data_flag=raw.get("turnoffdataflag"),
            )

        return self._execute("monitoring.start_date", op, retryable=True)

    def get_dialup_connection(self) -> DialupConnectionResponse:
        def op(client: Any) -> DialupConnectionResponse:
            raw = client.dial_up.connection()
            retry = client.dial_up.apn_retry()
            return DialupConnectionResponse(
                roam_auto_connect_enable=raw.get("RoamAutoConnectEnable"),
                max_idle_time=_parse_int(raw.get("MaxIdelTime")),
                connect_mode=raw.get("ConnectMode"),
                mtu=_parse_int(raw.get("MTU")),
                auto_dial_switch=raw.get("auto_dial_switch"),
                pdp_always_on=raw.get("pdp_always_on"),
                apn_retry_status=retry.get("retrystatus") if isinstance(retry, dict) else None,
            )

        return self._execute("dialup.connection", op, retryable=True)

    def get_dialup_profiles(self) -> DialupProfilesResponse:
        def op(client: Any) -> DialupProfilesResponse:
            raw = client.dial_up.profiles()
            profiles = [
                DialupProfileResponse(
                    index=_parse_int(p.get("Index")),
                    is_valid=_bool_str(p.get("IsValid")),
                    name=p.get("Name"),
                    apn_name=p.get("ApnName"),
                    apn_is_static=p.get("ApnIsStatic"),
                    auth_mode=p.get("AuthMode"),
                    ip_type=p.get("iptype"),
                    read_only=p.get("ReadOnly"),
                )
                for p in _entries(raw, "Profiles", "Profile")
            ]
            return DialupProfilesResponse(
                current_profile=_parse_int(raw.get("CurrentProfile")),
                profiles=profiles,
            )

        return self._execute("dialup.profiles", op, retryable=True)

    def get_dhcp(self) -> DhcpResponse:
        def op(client: Any) -> DhcpResponse:
            settings = client.dhcp.settings()
            switch = client.dhcp.feature_switch()
            return DhcpResponse(
                enabled=settings.dhcp_status,
                ip_address=settings.dhcp_ip_address,
                netmask=settings.dhcp_lan_netmask,
                start_ip_address=settings.dhcp_start_ip_address,
                end_ip_address=settings.dhcp_end_ip_address,
                lease_time_seconds=settings.dhcp_lease_time,
                dns_enabled=settings.dns_status,
                primary_dns=settings.primary_dns,
                secondary_dns=settings.secondary_dns,
                show_dns_setting=settings.show_dns_setting,
                feature_switch=DhcpFeatureSwitchResponse(
                    submask_editable=switch.get("submask_editable"),
                    lanip_private_check_enable=switch.get("lanip_private_check_enable"),
                    dhcpsdns_display=switch.get("dhcpsdns_display"),
                    dhcps_ipallconfig_display=switch.get("dhcps_ipallconfig_display"),
                    staticarp_display=switch.get("staticarp_display"),
                ),
            )

        return self._execute("dhcp.settings", op, retryable=True)

    def get_static_arp(self) -> StaticArpResponse:
        def op(client: Any) -> StaticArpResponse:
            raw = client.dhcp.static_arp_info()
            entries = _entries(raw, "staticarps") if isinstance(raw, dict) else _entries(raw)
            bindings = [
                {str(k): (None if v is None else str(v)) for k, v in entry.items()}
                for entry in entries
            ]
            return StaticArpResponse(bindings=bindings)

        return self._execute("dhcp.static_arp_info", op, retryable=True)

    def get_hosts(self) -> HostsResponse:
        def op(client: Any) -> HostsResponse:
            raw = client.system.hostinfo()
            host_dicts = raw if isinstance(raw, list) else _entries(raw, "Hosts", "Host")
            hosts = [
                HostResponse(
                    ip_address=h.get("IPAddress"),
                    ipv6_address=h.get("IPv6Address"),
                    mac_address=h.get("MACAddress"),
                    host_name=h.get("HostName"),
                    interface_type=h.get("InterfaceType"),
                    address_source=h.get("AddressSource"),
                    active=_bool_str(h.get("Active")),
                    wlan_active=_bool_str(h.get("WlanActive")),
                    is_guest=_bool_str(h.get("IsGuest")),
                    associated_time=str(h.get("AssociatedTime")) if h.get("AssociatedTime") is not None else None,
                    lease_time=str(h.get("LeaseTime")) if h.get("LeaseTime") is not None else None,
                    up_rate_bps=_parse_int(h.get("UpRate")),
                    down_rate_bps=_parse_int(h.get("DownRate")),
                    tx_kbytes=_parse_int(h.get("TxKBytes")),
                    rx_kbytes=_parse_int(h.get("RxKBytes")),
                )
                for h in host_dicts
                if isinstance(h, dict)
            ]
            return HostsResponse(hosts=hosts)

        return self._execute("system.hostinfo", op, retryable=True)

    def get_sim_status(self) -> SimStatusResponse:
        def op(client: Any) -> SimStatusResponse:
            pin = client.pin.status()
            lock = client.pin.simlock()
            return SimStatusResponse(
                sim_state=pin.get("SimState"),
                pin_opt_state=pin.get("PinOptState"),
                sim_pin_times_remaining=_parse_int(pin.get("SimPinTimes")),
                sim_puk_times_remaining=_parse_int(pin.get("SimPukTimes")),
                checkbox_checked=pin.get("Checkboxchecked"),
                simlock_enable=lock.get("SimLockEnable"),
                simlock_remain_times=_parse_int(lock.get("SimLockRemainTimes")),
                simlock_version=lock.get("SimLockVersion"),
            )

        return self._execute("pin.status", op, retryable=True)

    def get_time(self) -> TimeResponse:
        def op(client: Any) -> TimeResponse:
            info = client.s_ntp.timeinfo()
            switch = client.s_ntp.sntpswitch()
            return TimeResponse(
                sntp_enabled=switch.get("SntpSwitch"),
                sync_status=info.get("syncstatus"),
                time_sync_status=info.get("time_sync_status"),
                current_local_time=info.get("currentlocaltime"),
                local_timezone_name=info.get("localtimezonename"),
                current_timezone=info.get("currenttimezone"),
                timezone_idx=_parse_int(info.get("timezoneidx")),
                first_server=info.get("firstserver"),
                second_server=info.get("secondserver"),
            )

        return self._execute("sntp.timeinfo", op, retryable=True)

    def get_wlan_info(self) -> WlanInfoResponse:
        def op(client: Any) -> WlanInfoResponse:
            multi_switch = client.wlan.multi_switch_settings()
            radios_raw = client.wlan.status_switch_settings()
            basic = client.wlan.multi_basic_settings()
            security = client.wlan.multi_security_settings_ex()

            radios = [
                WlanRadioResponse(
                    index=_parse_int(r.get("index")),
                    enabled=_bool_str(r.get("wifienable")),
                    mode_list=r.get("ModeList"),
                    restrict_state=r.get("RestrictState"),
                )
                for r in _entries(radios_raw, "radios", "radio")
            ]

            networks: dict[int, WlanNetworkResponse] = {}
            for entry in _entries(basic, "Ssids", "Ssid"):
                idx = _parse_int(entry.get("Index"))
                if idx is None:
                    continue
                networks[idx] = WlanNetworkResponse(
                    index=idx,
                    enabled=_bool_str(entry.get("WifiEnable")),
                    ssid=entry.get("WifiSsid"),
                    broadcast=_bool_str(entry.get("WifiBroadcast")),
                    auth_mode=entry.get("WifiAuthmode"),
                    wpa_encryption_modes=entry.get("WifiWpaencryptionmodes"),
                    is_guest_network=_bool_str(entry.get("wifiisguestnetwork")),
                    guest_off_time=_parse_int(entry.get("wifiguestofftime")),
                )
            for entry in _entries(security, "ssids", "ssid"):
                idx = _parse_int(entry.get("Index"))
                if idx is None:
                    continue
                network = networks.setdefault(idx, WlanNetworkResponse(index=idx))
                network.enabled = _bool_str(entry.get("WifiEnable")) or network.enabled
                network.channel = _parse_int(entry.get("WifiChannel"))
                network.bandwidth = entry.get("wifibandwidth")
                network.mode = entry.get("WifiMode")
                network.pmf_switch = entry.get("pmf_switch")
                network.isolate = entry.get("WifiIsolate")

            return WlanInfoResponse(
                multi_ssid_status=multi_switch.get("multissidstatus") if isinstance(multi_switch, dict) else None,
                radios=radios,
                networks=[networks[k] for k in sorted(networks)],
            )

        return self._execute("wlan.info", op, retryable=True)

    def get_update_status(self) -> UpdateStatusResponse:
        def op(client: Any) -> UpdateStatusResponse:
            raw = client.online_update.status()
            return UpdateStatusResponse(
                current_component_status=_parse_int(raw.get("CurrentComponentStatus")),
                current_component_index=_parse_int(raw.get("CurrentComponentIndex")),
                total_components=_parse_int(raw.get("TotalComponents")),
                download_progress=_parse_int(raw.get("DownloadProgress")),
                upgrade_type=raw.get("upgradetype"),
                forced_update=raw.get("forcedupdate"),
                autodownload=raw.get("autodownload"),
            )

        return self._execute("online_update.status", op, retryable=True)

    # -- SMS ------------------------------------------------------------------

    def list_sms(self, *, page: int, count: int, box: int) -> SmsListResponse:
        def op(client: Any) -> SmsListResponse:
            raw = client.sms.get_sms_list(page=page, box_type=BoxTypeEnum(box), read_count=count)
            counts = client.sms.sms_count()
            messages_raw = raw.get("Messages", {}).get("Message", [])
            if isinstance(messages_raw, dict):
                messages_raw = [messages_raw]
            messages = [
                SmsMessageResponse(
                    id=int(m.get("Index", 0)),
                    from_phone=m.get("Phone"),
                    content=m.get("Content"),
                    date=m.get("Date"),
                    read=(_parse_int(m.get("Smstat")) == 1),
                )
                for m in messages_raw
            ]
            return SmsListResponse(
                page=page,
                count=_parse_int(raw.get("Count")) or len(messages),
                messages=messages,
                local_unread=_parse_int(counts.get("LocalUnread")),
                local_inbox=_parse_int(counts.get("LocalInbox")),
            )

        return self._execute("sms.list", op, retryable=True)

    def send_sms(self, *, recipients: list[str], text: str) -> SendSmsResponse:
        def op(client: Any) -> SendSmsResponse:
            result = client.sms.send_sms(list(recipients), text)
            if str(result) != str(ResponseEnum.OK.value):
                raise RouterUpstreamError(f"router did not confirm SMS send (response={result!r})")
            return SendSmsResponse(status="sent", recipients=len(recipients))

        # Never auto-retry: a timed-out send may already have been delivered.
        return self._execute("sms.send", op, retryable=False)

    def delete_sms(self, sms_id: int) -> SmsActionResponse:
        def op(client: Any) -> SmsActionResponse:
            client.sms.delete_sms(sms_id)
            return SmsActionResponse(status="deleted", id=sms_id)

        return self._execute("sms.delete", op, retryable=False)

    def mark_sms_read(self, sms_id: int) -> SmsActionResponse:
        def op(client: Any) -> SmsActionResponse:
            client.sms.set_read(sms_id)
            return SmsActionResponse(status="marked_read", id=sms_id)

        return self._execute("sms.set_read", op, retryable=False)

    # -- control (admin scope; endpoints curate exactly one safe action each) --

    def reboot(self) -> ControlResponse:
        def op(client: Any) -> ControlResponse:
            client.device.set_control(control=ControlModeEnum.REBOOT)
            return ControlResponse(status="rebooting")

        result = self._execute("device.reboot", op, retryable=False)
        # The device is going away: drop our (now dying) session so the next
        # call logs in fresh instead of talking to a corpse.
        with self._lock:
            self._invalidate()
            self._ready_cached = False
            self._ready_checked_at = 0.0
        return result

    def reconnect(self) -> ControlResponse:
        def op(client: Any) -> ControlResponse:
            client.net.reconnect()
            return ControlResponse(status="reconnecting")

        result = self._execute("network.reconnect", op, retryable=False)
        with self._lock:
            self._invalidate()  # re-registration may drop the session; relogin lazily
            self._ready_cached = False
            self._ready_checked_at = 0.0
        return result

    # -- LTE bandlock -----------------------------------------------------------

    def get_bands(self) -> BandsResponse:
        def op(client: Any) -> BandsResponse:
            mode = client.net.net_mode()
            mode_list = client.net.net_mode_list()
            return _bands_from_raw(mode, mode_list)

        return self._execute("network.bands.get", op, retryable=True)

    def set_bands(
        self,
        *,
        network_mode_name: str | None,
        lte_bands: list[int] | str | None,
    ) -> SetBandsResponse:
        def op(client: Any) -> SetBandsResponse:
            current = client.net.net_mode()
            mode_list = client.net.net_mode_list()

            supported = _supported_lte_bands(mode_list)
            if isinstance(lte_bands, list) and supported is not None:
                unsupported = [b for b in lte_bands if b not in supported]
                if unsupported:
                    raise RouterUpstreamError(
                        f"LTE bands not supported by this device: {unsupported} (supported: {supported})"
                    )

            mode_enum = (
                _NETWORK_MODE_BY_NAME[network_mode_name]
                if network_mode_name is not None
                else _NETWORK_MODE_BY_VALUE.get(str(current.get("NetworkMode", "")), NetworkModeEnum.MODE_AUTO)
            )
            # Preserve the existing 2G/3G NetworkBand bitmask verbatim unless
            # the caller is locking LTE only in auto mode -- we never invent one.
            network_band_raw = current.get("NetworkBand", "")
            if lte_bands is None:
                lte_mask = _parse_hex_mask(current.get("LTEBand", "0"))
            elif lte_bands == "all":
                lte_mask = LTE_ALL_MASK
            else:
                lte_mask = bands_to_mask(lte_bands)

            client.net.set_net_mode(
                lteband=lte_mask,
                networkband=str(network_band_raw),
                networkmode=mode_enum,
            )
            applied_bands: list[int] | str = "all" if lte_mask == LTE_ALL_MASK else mask_to_bands(lte_mask)
            return SetBandsResponse(
                status="applied",
                network_mode=mode_enum.name.removeprefix("MODE_").lower(),
                lte_bands=applied_bands,
            )

        result = self._execute("network.bands.set", op, retryable=False)
        with self._lock:
            self._invalidate()  # applying a lock may re-register/drop the session
            self._ready_cached = False
            self._ready_checked_at = 0.0
        return result


def _bands_from_raw(mode: dict, mode_list: dict) -> BandsResponse:
    mask = _parse_hex_mask(mode.get("LTEBand", "0"))
    lte_bands: list[int] | str = "all" if mask == LTE_ALL_MASK else mask_to_bands(mask)
    supported_modes: list[str] | None = None
    try:
        codes = mode_list["AccessList"]["Access"]
        supported_modes = [_mode_name(c) for c in codes]
    except (KeyError, TypeError):
        pass
    return BandsResponse(
        network_mode=_mode_name(mode.get("NetworkMode", "")),
        lte_bands=lte_bands,
        supported_lte_bands=_supported_lte_bands(mode_list),
        supported_network_modes=supported_modes,
    )
