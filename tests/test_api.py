from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_app
from app.schemas import (
    BandsResponse,
    ControlResponse,
    DeviceInfoResponse,
    SendSmsResponse,
    SetBandsResponse,
    SignalResponse,
    SmsActionResponse,
    SmsListResponse,
    SmsMessageResponse,
)
from app.service import SmsRateLimiter

ADMIN = {"Authorization": "Bearer admin-token"}
SMS_APP = {"Authorization": "Bearer sms-token"}
MONITOR = {"Authorization": "Bearer monitor-token"}


class FakeRouterService:
    def __init__(self):
        self.sms_limiter = SmsRateLimiter(max_sends=100, window_seconds=60)
        self.reachable = True
        self.sent: list[tuple] = []

    def ready(self):
        return self.reachable

    def close(self):
        pass

    def get_signal(self):
        return SignalResponse(rsrp_dbm=-82.0, band_info="B7")

    def get_device_info(self, *, include_identifiers):
        info = DeviceInfoResponse(device_name="FakeCPE")
        if include_identifiers:
            info.imei = "123456789012345"
        return info

    def get_network_status(self):
        from app.schemas import NetworkStatusResponse

        return NetworkStatusResponse(connection_status="1")

    def get_traffic(self):
        from app.schemas import TrafficResponse

        return TrafficResponse(total_download_bytes=2000)

    def list_sms(self, *, page, count, box):
        return SmsListResponse(
            page=page,
            count=1,
            messages=[SmsMessageResponse(id=7, from_phone="+49123", content="hi", date="2026-01-01", read=False)],
        )

    def send_sms(self, *, recipients, text):
        self.sent.append((recipients, text))
        return SendSmsResponse(status="sent", recipients=len(recipients))

    def delete_sms(self, sms_id):
        return SmsActionResponse(status="deleted", id=sms_id)

    def mark_sms_read(self, sms_id):
        return SmsActionResponse(status="marked_read", id=sms_id)

    def reboot(self):
        return ControlResponse(status="rebooting")

    def reconnect(self):
        return ControlResponse(status="reconnecting")

    def get_bands(self):
        return BandsResponse(network_mode="4g_only", lte_bands=[1, 7, 20], supported_lte_bands=[1, 3, 7, 20])

    def set_bands(self, *, network_mode_name, lte_bands):
        return SetBandsResponse(status="applied", network_mode=network_mode_name or "4g_only", lte_bands=lte_bands or [1, 7, 20])


@pytest.fixture()
def client():
    settings = Settings(
        _env_file=None,
        router_password="secret",
        api_tokens=[
            {"name": "admin", "token": "admin-token", "scopes": ["status:read", "sms:read", "sms:send", "sms:manage", "control", "identifiers:read"]},
            {"name": "sms-app", "token": "sms-token", "scopes": ["status:read", "sms:read", "sms:send"]},
            {"name": "monitor", "token": "monitor-token", "scopes": ["status:read"]},
        ],
    )
    app = create_app(settings, router_service=FakeRouterService())
    with TestClient(app) as test_client:
        yield test_client


def test_live_needs_no_auth(client):
    resp = client.get("/health/live")
    assert resp.status_code == 200
    assert resp.json() == {"status": "ok"}


def test_missing_token_is_401_envelope(client):
    resp = client.get("/api/v1/device/signal")
    assert resp.status_code == 401
    assert resp.json()["error"]["code"] == "unauthorized"


def test_invalid_token_is_401(client):
    resp = client.get("/api/v1/device/signal", headers={"Authorization": "Bearer nope"})
    assert resp.status_code == 401


def test_monitor_can_read_status_but_not_sms(client):
    assert client.get("/api/v1/device/signal", headers=MONITOR).status_code == 200
    resp = client.get("/api/v1/sms", headers=MONITOR)
    assert resp.status_code == 403
    assert resp.json()["error"]["code"] == "insufficient_scope"


def test_sms_app_can_send_but_not_reboot_or_identifiers(client):
    resp = client.post("/api/v1/sms", headers=SMS_APP, json={"to": ["+49123456789"], "text": "hello"})
    assert resp.status_code == 200
    assert resp.json() == {"status": "sent", "recipients": 1}
    assert client.post("/api/v1/device/reboot", headers=SMS_APP).status_code == 403
    assert client.get("/api/v1/device/identifiers", headers=SMS_APP).status_code == 403


def test_admin_reboot_and_bands(client):
    resp = client.post("/api/v1/device/reboot", headers=ADMIN)
    assert resp.status_code == 202
    assert resp.json() == {"status": "rebooting"}

    resp = client.get("/api/v1/network/bands", headers=ADMIN)
    assert resp.status_code == 200
    assert resp.json()["lte_bands"] == [1, 7, 20]

    resp = client.put("/api/v1/network/bands", headers=ADMIN, json={"lte_bands": [3, 7], "network_mode": "auto"})
    assert resp.status_code == 200
    assert resp.json()["lte_bands"] == [3, 7]


def test_bands_validation_rejects_out_of_range(client):
    resp = client.put("/api/v1/network/bands", headers=ADMIN, json={"lte_bands": [999]})
    assert resp.status_code == 422
    assert resp.json()["error"]["code"] == "validation_error"


def test_send_sms_validation_rejects_bad_phone(client):
    resp = client.post("/api/v1/sms", headers=ADMIN, json={"to": ["not-a-phone"], "text": "x"})
    assert resp.status_code == 422
    assert resp.json()["error"]["code"] == "validation_error"


def test_device_curated_vs_identifiers(client):
    curated = client.get("/api/v1/device", headers=SMS_APP)
    assert curated.status_code == 200
    assert curated.json()["imei"] is None
    full = client.get("/api/v1/device/identifiers", headers=ADMIN)
    assert full.json()["imei"] == "123456789012345"


def test_openapi_declares_bearer_scheme_for_swagger_authorize_button(client):
    schema = client.get("/openapi.json").json()
    schemes = schema["components"]["securitySchemes"]
    assert schemes["bearerAuth"]["type"] == "http"
    assert schemes["bearerAuth"]["scheme"] == "bearer"
    # Protected operations carry the requirement; public ones don't.
    assert schema["paths"]["/api/v1/device/signal"]["get"]["security"] == [{"bearerAuth": []}]
    assert "security" not in schema["paths"]["/health/live"]["get"]


def test_x_api_key_header_still_works(client):
    resp = client.get("/api/v1/device/signal", headers={"X-API-Key": "admin-token"})
    assert resp.status_code == 200


def test_double_bearer_prefix_is_tolerated(client):
    # Paste "Bearer <token>" (with prefix) into Swagger's Authorize box.
    resp = client.get("/api/v1/device/signal", headers={"Authorization": "Bearer Bearer admin-token"})
    assert resp.status_code == 200


def test_ready_requires_auth_and_reports_state(client):
    assert client.get("/health/ready").status_code == 401
    resp = client.get("/health/ready", headers=MONITOR)
    assert resp.status_code == 200
    assert resp.json() == {"status": "ready", "router_reachable": True}
