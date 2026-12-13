from __future__ import annotations

from types import SimpleNamespace

import pytest

from app.config import Settings
from app.errors import RouterAuthFailedError, RouterBusyError, RouterSessionError, RouterUpstreamError
from app.service import RouterService, bands_to_mask, mask_to_bands
from huawei_lte_api.enums.net import NetworkModeEnum
from huawei_lte_api.exceptions import (
    LoginErrorUsernamePasswordWrongException,
    ResponseErrorLoginRequiredException,
)


def make_settings(**overrides) -> Settings:
    kwargs = dict(router_password="secret", router_ip="192.168.8.1", proxy_url="socks5h://127.0.0.1:1080")
    kwargs.update(overrides)
    return Settings(_env_file=None, **kwargs)


class FakeHandle:
    def __init__(self, client):
        self.client = client
        self.closed = False

    def __enter__(self):
        if isinstance(self.client, Exception):
            raise self.client
        return self.client

    def __exit__(self, *args):
        self.closed = True


def make_fake_factory(state: dict):
    """Factory whose clients share `state` counters/behaviour flags."""
    handles: list[FakeHandle] = []

    def factory(settings):
        def signal():
            state["signal_attempts"] = state.get("signal_attempts", 0) + 1
            if state.get("fail_signal_once") and state["signal_attempts"] == 1:
                raise ResponseErrorLoginRequiredException("login required", 100002)
            return {"rsrp": "-82dBm", "rsrq": "-7.0dB", "rssi": "-55dBm", "sinr": "25dB", "bandInfo": "B7", "plmn": "26202"}

        def send_sms(phones, text):
            state["send_attempts"] = state.get("send_attempts", 0) + 1
            if state.get("fail_send_session"):
                raise ResponseErrorLoginRequiredException("login required", 100002)
            state["sent"] = (phones, text)
            return "OK"

        def net_mode():
            return {"NetworkMode": "03", "NetworkBand": "2000004680380", "LTEBand": "80041"}

        def net_mode_list():
            return {
                "AccessList": {"Access": ["00", "08", "03"]},
                "BandList": {"Band": [{"Name": "All bands", "Value": "3fffffff"}]},
                "LTEBandList": {
                    "LTEBand": [
                        {
                            "Name": "LTE BC1/LTE BC3/LTE BC5/LTE BC7/LTE BC8/LTE BC20/LTE BC28/LTE BC38/LTE BC40/LTE BC41/LTE BC42/LTE BC43",
                            "Value": "7a0080800d5",
                        },
                        {"Name": "All bands", "Value": "7fffffffffffffff"},
                    ]
                },
            }

        def set_net_mode(lteband, networkband, networkmode):
            state.setdefault("set_net_mode_calls", []).append(
                {"lteband": lteband, "networkband": networkband, "networkmode": networkmode}
            )
            return "OK"

        client = SimpleNamespace(
            device=SimpleNamespace(
                signal=signal,
                information=lambda: {"DeviceName": "FakeCPE", "Imei": "123456789012345", "uptime": "100"},
                set_control=lambda control: state.__setitem__("control", control),
            ),
            sms=SimpleNamespace(
                get_sms_list=lambda page, box_type, read_count: {
                    "Count": "1",
                    "Messages": {"Message": {"Index": "42", "Phone": "+49123", "Content": "hi", "Date": "2026-01-01 00:00:00", "Smstat": "1"}},
                },
                sms_count=lambda: {"LocalUnread": "2", "LocalInbox": "9"},
                send_sms=send_sms,
                delete_sms=lambda sms_id: "OK",
                set_read=lambda sms_id: "OK",
            ),
            net=SimpleNamespace(
                current_plmn=lambda: {"Numeric": "26202", "FullName": "Vodafone", "Rat": "7"},
                net_mode=net_mode,
                net_mode_list=net_mode_list,
                set_net_mode=set_net_mode,
                reconnect=lambda: "OK",
            ),
            monitoring=SimpleNamespace(
                status=lambda: {"ConnectionStatus": "1", "CurrentNetworkType": "LTE", "WifiStatus": "1"},
                traffic_statistics=lambda: {"CurrentDownload": "1000", "TotalDownload": "2000"},
                month_statistics=lambda: {"CurrentMonthDownload": "3000"},
            ),
        )
        handle = FakeHandle(state["enter_error"] if state.get("enter_error") else client)
        handles.append(handle)
        return handle

    factory.handles = handles  # type: ignore[attr-defined]
    return factory


def test_band_mask_roundtrip():
    assert bands_to_mask([1, 7, 20]) == 0x80041
    assert mask_to_bands(0x80041) == [1, 7, 20]
    assert mask_to_bands(0) == []


def test_get_bands_parses_live_shape():
    state: dict = {}
    service = RouterService(make_settings(), client_factory=make_fake_factory(state))
    bands = service.get_bands()
    assert bands.network_mode == "4g_only"
    assert bands.lte_bands == [1, 7, 20]
    assert bands.supported_lte_bands == [1, 3, 5, 7, 8, 20, 28, 38, 40, 41, 42, 43]


def test_set_bands_preserves_networkband_and_converts_human_bands():
    state: dict = {}
    service = RouterService(make_settings(), client_factory=make_fake_factory(state))
    result = service.set_bands(network_mode_name="auto", lte_bands=[3, 7])
    call = state["set_net_mode_calls"][0]
    assert call["networkband"] == "2000004680380"  # preserved verbatim
    assert call["lteband"] == bands_to_mask([3, 7])
    assert call["networkmode"] is NetworkModeEnum.MODE_AUTO
    assert result.lte_bands == [3, 7]
    assert result.network_mode == "auto"


def test_set_bands_rejects_unsupported_band():
    state: dict = {}
    service = RouterService(make_settings(), client_factory=make_fake_factory(state))
    with pytest.raises(RouterUpstreamError, match="not supported"):
        service.set_bands(network_mode_name=None, lte_bands=[2])


def test_signal_retries_once_on_session_error():
    state = {"fail_signal_once": True}
    service = RouterService(make_settings(), client_factory=make_fake_factory(state))
    signal = service.get_signal()
    assert signal.rsrp_dbm == -82.0
    assert state["signal_attempts"] == 2


def test_send_sms_never_retried_on_session_error():
    state = {"fail_send_session": True}
    factory = make_fake_factory(state)
    service = RouterService(make_settings(), client_factory=factory)
    with pytest.raises(RouterSessionError):
        service.send_sms(recipients=["+49123"], text="hello")
    assert state["send_attempts"] == 1
    assert factory.handles[0].closed  # stale session invalidated


def test_invalid_credentials_map_to_auth_failed():
    state = {"enter_error": LoginErrorUsernamePasswordWrongException("wrong password", 1003)}
    service = RouterService(make_settings(), client_factory=make_fake_factory(state))
    with pytest.raises(RouterAuthFailedError):
        service.get_signal()


def test_lock_timeout_raises_busy():
    state: dict = {}
    service = RouterService(make_settings(lock_timeout_seconds=0.05), client_factory=make_fake_factory(state))
    service._lock.acquire()
    try:
        with pytest.raises(RouterBusyError):
            service.get_signal()
    finally:
        service._lock.release()


def test_sms_list_normalizes_single_dict_message():
    state: dict = {}
    service = RouterService(make_settings(), client_factory=make_fake_factory(state))
    result = service.list_sms(page=1, count=20, box=1)
    assert result.count == 1
    assert result.messages[0].id == 42
    assert result.messages[0].read is True
    assert result.local_unread == 2
