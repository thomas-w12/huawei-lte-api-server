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
    ControlResponse,
    DeviceInfoResponse,
    NetworkStatusResponse,
    SendSmsResponse,
    SetBandsResponse,
    SignalResponse,
    SmsActionResponse,
    SmsListResponse,
    SmsMessageResponse,
    TrafficResponse,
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
            return info

        return self._execute("device.information", op, retryable=True)

    def get_network_status(self) -> NetworkStatusResponse:
        def op(client: Any) -> NetworkStatusResponse:
            status = client.monitoring.status()
            plmn = client.net.current_plmn()
            mode = client.net.net_mode()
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
            )

        return self._execute("monitoring.traffic", op, retryable=True)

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
