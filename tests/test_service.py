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
                basic_information=lambda: {
                    "classify": "cpe",
                    "multimode": "1",
                    "devicename": "FakeCPE",
                    "spreadname_en": "Fake CPE",
                    "spreadname_zh": "Fake CPE",
                    "sim_save_pin_enable": "0",
                },
                boot_time=lambda: {"boot_time": "2026-01-01 00:00:00"},
                nbr_cell_info=lambda: {"nbrcell_ltelist": "6300,B20,10,-71dBm;;100,B1,364,-74dBm;", "nbrcell_nrlist": None},
                sec_cell_info=lambda: {"lteseccell_list": "100,B1,20MHz,364,-74dBm;", "nrseccell_list": None},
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
                register=lambda: {"Mode": "0", "Plmn": "26202", "Rat": "7"},
                cell_info=lambda: {"cellinfo": "014D2307", "lac": "BBA3"},
            ),
            monitoring=SimpleNamespace(
                status=lambda: {"ConnectionStatus": "1", "CurrentNetworkType": "LTE", "WifiStatus": "1"},
                traffic_statistics=lambda: {"CurrentDownload": "1000", "TotalDownload": "2000"},
                month_statistics=lambda: {"CurrentMonthDownload": "3000"},
                start_date=lambda: {"StartDay": "1", "DataLimit": "0MB", "MonthThreshold": "90", "DayThreshold": "90"},
                best_position_status=lambda: {"funcStatus": "0"},
                best_position_result=lambda: {},
                best_position_result_v2=lambda: {},
                best_signal_position_remind=lambda: {"bestSignalPositionRemind": "0", "poorSignalStatusRemind": "1"},
            ),
            dial_up=SimpleNamespace(
                connection=lambda: {
                    "RoamAutoConnectEnable": "0",
                    "MaxIdelTime": "0",
                    "ConnectMode": "0",
                    "MTU": "1500",
                    "auto_dial_switch": "1",
                    "pdp_always_on": "0",
                },
                apn_retry=lambda: {"retrystatus": "0"},
                profiles=lambda: {
                    "CurrentProfile": "1",
                    "Profiles": {
                        "Profile": [
                            {
                                "Index": "1",
                                "IsValid": "1",
                                "Name": "fake-apn",
                                "ApnName": "fake-apn",
                                "ApnIsStatic": "0",
                                "AuthMode": "0",
                                "iptype": "1",
                                "ReadOnly": "0",
                                "Username": "secret-user",
                                "Password": "secret-pass",
                            }
                        ]
                    },
                },
            ),
            dhcp=SimpleNamespace(
                settings=lambda: SimpleNamespace(
                    dhcp_status=True,
                    dhcp_ip_address="192.168.8.1",
                    dhcp_lan_netmask="255.255.255.0",
                    dhcp_start_ip_address="192.168.8.100",
                    dhcp_end_ip_address="192.168.8.200",
                    dhcp_lease_time=86400,
                    dns_status=True,
                    primary_dns="1.1.1.1",
                    secondary_dns="8.8.8.8",
                    show_dns_setting=None,
                ),
                feature_switch=lambda: {"submask_editable": "0"},
                static_arp_info=lambda: {"staticarps": None},
            ),
            system=SimpleNamespace(
                hostinfo=lambda: [
                    {
                        "IPAddress": "192.168.8.50",
                        "MACAddress": "AA:BB:CC:DD:EE:FF",
                        "HostName": "laptop",
                        "Active": "1",
                        "WlanActive": "1",
                        "UpRate": "1234",
                        "DownRate": "5678",
                        "SerialNumber": "should-not-leak",
                        "Cookie": "should-not-leak",
                    }
                ],
                deviceinfoex=lambda: {"FriendlyName": "FakeCPE", "DeviceIconType": "router"},
            ),
            pin=SimpleNamespace(
                status=lambda: {"SimState": "257", "PinOptState": "258", "SimPinTimes": "3", "SimPukTimes": "10", "Checkboxchecked": "1"},
                simlock=lambda: {"SimLockEnable": "0", "SimLockRemainTimes": "10", "SimLockVersion": "5"},
            ),
            s_ntp=SimpleNamespace(
                timeinfo=lambda: {"syncstatus": "Synchronized", "currentlocaltime": "2026-01-01T00:00:00", "firstserver": "ntp.example"},
                sntpswitch=lambda: {"SntpSwitch": "1"},
            ),
            wlan=SimpleNamespace(
                multi_switch_settings=lambda: {"multissidstatus": "1"},
                status_switch_settings=lambda: {"radios": {"radio": [{"index": "0", "wifienable": "1", "ModeList": "auto", "RestrictState": "0", "ID": "secret-id"}]}},
                multi_basic_settings=lambda: {
                    "Ssids": {
                        "Ssid": [
                            {
                                "Index": "0",
                                "WifiEnable": "1",
                                "WifiSsid": "fake-ssid",
                                "WifiBroadcast": "1",
                                "WifiAuthmode": "WPA2PSK",
                                "WifiWpaencryptionmodes": "AES",
                                "wifiisguestnetwork": "0",
                                "wifiguestofftime": "0",
                                "WifiWpapsk": "secret-wifi-pass",
                                "WifiWepKey1": "secret-wep",
                                "WifiRadiusKey": "secret-radius",
                                "WifiMac": "AA:BB:CC:DD:EE:FF",
                            }
                        ]
                    }
                },
                multi_security_settings_ex=lambda: {
                    "ssids": {
                        "ssid": [
                            {
                                "Index": "0",
                                "WifiEnable": "1",
                                "WifiChannel": "6",
                                "wifibandwidth": "20MHz",
                                "WifiMode": "11bgn",
                                "pmf_switch": "0",
                                "WifiIsolate": "0",
                            }
                        ]
                    }
                },
            ),
            online_update=SimpleNamespace(
                status=lambda: {"CurrentComponentStatus": "12", "TotalComponents": "1", "DownloadProgress": "0", "upgradetype": "0", "forcedupdate": "0", "autodownload": "0"}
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


def test_cells_splits_semicolon_entries():
    state: dict = {}
    service = RouterService(make_settings(), client_factory=make_fake_factory(state))
    result = service.get_cells()
    assert result.serving_cell_id == "014D2307"
    assert result.neighbor_lte == ["6300,B20,10,-71dBm", "100,B1,364,-74dBm"]
    assert result.neighbor_nr == []
    assert result.secondary_lte == ["100,B1,20MHz,364,-74dBm"]


def test_dialup_profiles_never_expose_credentials():
    state: dict = {}
    service = RouterService(make_settings(), client_factory=make_fake_factory(state))
    result = service.get_dialup_profiles()
    dumped = str(result.model_dump())
    assert "secret-user" not in dumped
    assert "secret-pass" not in dumped
    assert not hasattr(result.profiles[0], "username")
    assert result.profiles[0].apn_name == "fake-apn"


def test_wlan_info_merges_ssids_and_never_exposes_keys():
    state: dict = {}
    service = RouterService(make_settings(), client_factory=make_fake_factory(state))
    result = service.get_wlan_info()
    dumped = str(result.model_dump())
    for secret in ("secret-wifi-pass", "secret-wep", "secret-radius", "secret-id"):
        assert secret not in dumped
    assert len(result.networks) == 1
    network = result.networks[0]
    assert network.ssid == "fake-ssid"
    assert network.channel == 6
    assert network.bandwidth == "20MHz"
    assert network.enabled is True


def test_hosts_whitelist_excludes_serial_and_cookie():
    state: dict = {}
    service = RouterService(make_settings(), client_factory=make_fake_factory(state))
    result = service.get_hosts()
    dumped = str(result.model_dump())
    assert "should-not-leak" not in dumped
    assert result.hosts[0].ip_address == "192.168.8.50"
    assert result.hosts[0].up_rate_bps == 1234


def test_network_status_includes_registration():
    state: dict = {}
    service = RouterService(make_settings(), client_factory=make_fake_factory(state))
    result = service.get_network_status()
    assert result.registration_mode == "0"
    assert result.registration_rat == "7"


def test_sms_list_normalizes_single_dict_message():
    state: dict = {}
    service = RouterService(make_settings(), client_factory=make_fake_factory(state))
    result = service.list_sms(page=1, count=20, box=1)
    assert result.count == 1
    assert result.messages[0].id == 42
    assert result.messages[0].read is True
    assert result.local_unread == 2
