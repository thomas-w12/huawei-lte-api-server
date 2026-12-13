from __future__ import annotations

import re
from typing import Literal

from pydantic import BaseModel, Field, field_validator

PHONE_RE = re.compile(r"^\+?[0-9]{5,20}$")


def _parse_float_unit(value: object) -> float | None:
    """'-82dBm' -> -82.0, '-7.0dB' -> -7.0; unparseable/None -> None."""
    if value is None:
        return None
    match = re.search(r"-?\d+(?:\.\d+)?", str(value))
    return float(match.group()) if match else None


def _parse_int(value: object) -> int | None:
    if value is None:
        return None
    try:
        return int(str(value))
    except ValueError:
        return None


class SignalResponse(BaseModel):
    rsrp_dbm: float | None = None
    rsrq_db: float | None = None
    rssi_dbm: float | None = None
    sinr_db: float | None = None
    band: str | None = None
    band_info: str | None = None
    cell_id: str | None = None
    tac: str | None = None
    plmn: str | None = None
    mode: str | None = None
    carrier_aggregation_bands: str | None = None
    # Additional fields reported by device/signal on newer firmware;
    # null where the radio/access technology does not provide them.
    pci: int | None = None
    sc: int | None = None
    rscp_dbm: float | None = None
    ecio_db: float | None = None
    ul_bandwidth: str | None = None
    dl_bandwidth: str | None = None
    txpower: str | None = None
    tdd: str | None = None
    ul_mcs: str | None = None
    dl_mcs: str | None = None
    earfcn: str | None = None
    rrc_status: str | None = None
    lac: str | None = None
    nei_cell_id: str | None = None
    ims: str | None = None
    qci: str | None = None
    ncgi: str | None = None
    lte_ul_freq: int | None = None
    lte_dl_freq: int | None = None
    ul_frequency: str | None = None
    dl_frequency: str | None = None
    transmode: str | None = None
    enodeb_id: str | None = None
    cqi0: int | None = None
    cqi1: int | None = None
    scc_pci: int | None = None
    nr_ul_bandwidth: str | None = None
    nr_dl_bandwidth: str | None = None
    nr_ul_mcs: str | None = None
    nr_dl_mcs: str | None = None
    nr_txpower: str | None = None
    nr_earfcn: str | None = None
    nr_sinr_db: float | None = None
    nr_rsrp_dbm: float | None = None
    nr_rssi_dbm: float | None = None
    nr_rsrq_db: float | None = None
    nr_bler: str | None = None
    nr_cqi0: int | None = None
    nr_cqi1: int | None = None


class DeviceInfoResponse(BaseModel):
    device_name: str | None = None
    manufacturer: str | None = None
    hardware_version: str | None = None
    software_version: str | None = None
    webui_version: str | None = None
    classify: str | None = None
    support_mode: str | None = None
    work_mode: str | None = None
    uptime_seconds: int | None = None
    parameter_version: str | None = None
    ini_version: str | None = None
    mccmnc: str | None = None
    subnet_mask: str | None = None
    spread_name_en: str | None = None
    spread_name_zh: str | None = None
    friendly_name: str | None = None
    device_icon_type: str | None = None
    # Identifiers: only populated on the identifiers:read-scoped endpoint
    serial_number: str | None = None
    imei: str | None = None
    imsi: str | None = None
    iccid: str | None = None
    msisdn: str | None = None
    mac_address_1: str | None = None
    mac_address_2: str | None = None
    wan_ip_address: str | None = None
    wan_ipv6_address: str | None = None
    wifi_mac_address_1: str | None = None
    wifi_mac_address_2: str | None = None
    imei_svn: str | None = None


class BasicInfoResponse(BaseModel):
    """device/basic_information + device/boot_time."""

    classify: str | None = None
    multimode: str | None = None
    device_name: str | None = None
    spread_name_en: str | None = None
    spread_name_zh: str | None = None
    sim_save_pin_enable: bool | None = None
    boot_time: str | None = None


class NetworkStatusResponse(BaseModel):
    connection_status: str | None = None
    service_status: str | None = None
    sim_status: str | None = None
    current_network_type: str | None = None
    roaming_status: str | None = None
    wifi_status: str | None = None
    current_wifi_users: int | None = None
    signal_strength: int | None = None
    plmn_numeric: str | None = None
    plmn_name: str | None = None
    rat: str | None = None
    network_mode: str | None = None
    wifi_connection_status: str | None = None
    signal_icon: int | None = None
    service_domain: str | None = None
    battery_status: str | None = None
    battery_level: int | None = None
    battery_percent: int | None = None
    battery_charger_type: str | None = None
    simlock_status: str | None = None
    primary_dns: str | None = None
    secondary_dns: str | None = None
    primary_ipv6_dns: str | None = None
    secondary_ipv6_dns: str | None = None
    wifi_frequency: str | None = None
    flymode: str | None = None
    total_wifi_users: int | None = None
    current_network_type_ex: str | None = None
    max_signal: int | None = None
    wifi_indoor_only: str | None = None
    cell_roam: str | None = None
    classify: str | None = None
    usb_up: str | None = None
    wifi_switch_status: str | None = None
    speed_limit_status: str | None = None
    poor_signal_status: str | None = None
    signal_icon_nr: int | None = None
    endc_status: str | None = None
    hvdcp_online: str | None = None
    registration_mode: str | None = None
    registration_plmn: str | None = None
    registration_rat: str | None = None


class TrafficResponse(BaseModel):
    # traffic_statistics
    current_connect_time_seconds: int | None = None
    current_upload_bytes: int | None = None
    current_download_bytes: int | None = None
    current_upload_rate_bps: int | None = None
    current_download_rate_bps: int | None = None
    total_upload_bytes: int | None = None
    total_download_bytes: int | None = None
    total_connect_time_seconds: int | None = None
    # month_statistics
    month_download_bytes: int | None = None
    month_upload_bytes: int | None = None
    current_day_used_bytes: int | None = None
    month_duration_seconds: int | None = None
    month_last_clear_time: str | None = None
    current_day_duration_seconds: int | None = None
    show_traffic: str | None = None


class DataLimitResponse(BaseModel):
    start_day: int | None = None
    data_limit: str | None = None
    data_limit_awoke: str | None = None
    month_threshold_percent: int | None = None
    day_threshold_percent: int | None = None
    set_month_data: str | None = None
    traffic_max_limit: str | None = None
    turnoff_data_enable: str | None = None
    turnoff_data_switch: str | None = None
    turnoff_data_flag: str | None = None


class CellsResponse(BaseModel):
    """Serving / neighbour / secondary cells.

    The neighbour and secondary lists are returned by the device as
    semicolon-separated entry strings; they are preserved verbatim
    (one string per entry) because field layouts vary by radio technology.
    """

    serving_cell_id: str | None = None
    lac: str | None = None
    neighbor_lte: list[str] = Field(default_factory=list)
    neighbor_nr: list[str] = Field(default_factory=list)
    secondary_lte: list[str] = Field(default_factory=list)
    secondary_nr: list[str] = Field(default_factory=list)


class BestPositionResponse(BaseModel):
    func_status: str | None = None
    remind_best_signal: str | None = None
    remind_poor_signal: str | None = None
    result: dict = Field(default_factory=dict)
    result_v2: dict = Field(default_factory=dict)


class DialupConnectionResponse(BaseModel):
    roam_auto_connect_enable: str | None = None
    max_idle_time: int | None = None
    connect_mode: str | None = None
    mtu: int | None = None
    auto_dial_switch: str | None = None
    pdp_always_on: str | None = None
    apn_retry_status: str | None = None


class DialupProfileResponse(BaseModel):
    """Whitelisted profile fields -- credentials (username/password) and
    static addressing are deliberately not exposed."""

    index: int | None = None
    is_valid: bool | None = None
    name: str | None = None
    apn_name: str | None = None
    apn_is_static: str | None = None
    auth_mode: str | None = None
    ip_type: str | None = None
    read_only: str | None = None


class DialupProfilesResponse(BaseModel):
    current_profile: int | None = None
    profiles: list[DialupProfileResponse] = Field(default_factory=list)


class DhcpFeatureSwitchResponse(BaseModel):
    submask_editable: str | None = None
    lanip_private_check_enable: str | None = None
    dhcpsdns_display: str | None = None
    dhcps_ipallconfig_display: str | None = None
    staticarp_display: str | None = None


class DhcpResponse(BaseModel):
    enabled: bool | None = None
    ip_address: str | None = None
    netmask: str | None = None
    start_ip_address: str | None = None
    end_ip_address: str | None = None
    lease_time_seconds: int | None = None
    dns_enabled: bool | None = None
    primary_dns: str | None = None
    secondary_dns: str | None = None
    show_dns_setting: bool | None = None
    feature_switch: DhcpFeatureSwitchResponse | None = None


class StaticArpResponse(BaseModel):
    """Static ARP/DHCP bindings as raw device entries (identifiers scope)."""

    bindings: list[dict[str, str | None]] = Field(default_factory=list)


class HostResponse(BaseModel):
    """One connected LAN host (whitelisted fields only)."""

    ip_address: str | None = None
    ipv6_address: str | None = None
    mac_address: str | None = None
    host_name: str | None = None
    interface_type: str | None = None
    address_source: str | None = None
    active: bool | None = None
    wlan_active: bool | None = None
    is_guest: bool | None = None
    associated_time: str | None = None
    lease_time: str | None = None
    up_rate_bps: int | None = None
    down_rate_bps: int | None = None
    tx_kbytes: int | None = None
    rx_kbytes: int | None = None


class HostsResponse(BaseModel):
    hosts: list[HostResponse] = Field(default_factory=list)


class SimStatusResponse(BaseModel):
    sim_state: str | None = None
    pin_opt_state: str | None = None
    sim_pin_times_remaining: int | None = None
    sim_puk_times_remaining: int | None = None
    checkbox_checked: str | None = None
    simlock_enable: str | None = None
    simlock_remain_times: int | None = None
    simlock_version: str | None = None


class TimeResponse(BaseModel):
    sntp_enabled: str | None = None
    sync_status: str | None = None
    time_sync_status: str | None = None
    current_local_time: str | None = None
    local_timezone_name: str | None = None
    current_timezone: str | None = None
    timezone_idx: int | None = None
    first_server: str | None = None
    second_server: str | None = None


class WlanRadioResponse(BaseModel):
    index: int | None = None
    enabled: bool | None = None
    mode_list: str | None = None
    restrict_state: str | None = None


class WlanNetworkResponse(BaseModel):
    """Whitelisted WLAN fields -- keys/passwords are never exposed."""

    index: int | None = None
    enabled: bool | None = None
    ssid: str | None = None
    broadcast: bool | None = None
    auth_mode: str | None = None
    wpa_encryption_modes: str | None = None
    is_guest_network: bool | None = None
    guest_off_time: int | None = None
    channel: int | None = None
    bandwidth: str | None = None
    mode: str | None = None
    pmf_switch: str | None = None
    isolate: str | None = None


class WlanInfoResponse(BaseModel):
    multi_ssid_status: str | None = None
    radios: list[WlanRadioResponse] = Field(default_factory=list)
    networks: list[WlanNetworkResponse] = Field(default_factory=list)


class UpdateStatusResponse(BaseModel):
    current_component_status: int | None = None
    current_component_index: int | None = None
    total_components: int | None = None
    download_progress: int | None = None
    upgrade_type: str | None = None
    forced_update: str | None = None
    autodownload: str | None = None


class SmsMessageResponse(BaseModel):
    id: int
    from_phone: str | None = None
    content: str | None = None
    date: str | None = None
    read: bool | None = None


class SmsListResponse(BaseModel):
    page: int
    count: int
    messages: list[SmsMessageResponse]
    local_unread: int | None = None
    local_inbox: int | None = None


class SendSmsRequest(BaseModel):
    to: list[str] = Field(min_length=1, max_length=10)
    text: str = Field(min_length=1, max_length=1000)

    @field_validator("to")
    @classmethod
    def _validate_phones(cls, v: list[str]) -> list[str]:
        cleaned = [re.sub(r"[\s\-()]", "", p) for p in v]
        for phone in cleaned:
            if not PHONE_RE.match(phone):
                raise ValueError(f"invalid phone number: {phone!r}")
        return cleaned


class SendSmsResponse(BaseModel):
    status: Literal["sent"] = "sent"
    recipients: int


class SmsActionResponse(BaseModel):
    status: str
    id: int


class BandsResponse(BaseModel):
    network_mode: str
    lte_bands: list[int] | Literal["all"]
    supported_lte_bands: list[int] | None = None
    supported_network_modes: list[str] | None = None


NetworkModeName = Literal[
    "auto",
    "2g_only",
    "3g_only",
    "3g_2g_auto",
    "4g_only",
    "4g_2g_auto",
    "4g_3g_auto",
]


class SetBandsRequest(BaseModel):
    """Partial update: omitted fields keep the router's current values."""

    network_mode: NetworkModeName | None = None
    lte_bands: list[int] | Literal["all"] | None = None

    @field_validator("lte_bands")
    @classmethod
    def _validate_bands(cls, v: object) -> object:
        if isinstance(v, list):
            if not v:
                raise ValueError("lte_bands must not be empty (omit the field to keep current)")
            if any(not (1 <= b <= 71) for b in v):
                raise ValueError("LTE band numbers must be in range 1..71")
            return sorted(set(v))
        return v


class SetBandsResponse(BaseModel):
    status: Literal["applied"] = "applied"
    network_mode: str
    lte_bands: list[int] | Literal["all"]


class ControlResponse(BaseModel):
    status: str


class HealthResponse(BaseModel):
    status: str


class ReadyResponse(BaseModel):
    status: str
    router_reachable: bool
