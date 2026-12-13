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
