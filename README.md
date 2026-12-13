# Huawei LTE Router API

A FastAPI service that exposes a curated HTTP API for Huawei LTE/5G routers and CPE devices supported by [`huawei-lte-api`](https://github.com/Salamek/huawei-lte-api).

Applications call this service with a bearer token and never need to know the router's address or credentials, or how the host running the service reaches the router's network. Typical uses include reading cellular signal and traffic statistics, managing SMS messages, and — for privileged callers — reconnecting, rebooting, or changing LTE band settings.

```
clients (private network / VPN / same host)
   │  Authorization: Bearer <token>
   ▼
FastAPI (1 worker) ── RouterService (lock, one login session)
   │  optional configured proxy (PROXY_URL)
   ▼
Huawei router
```

## Features

- Device information and cellular signal (RSRP/RSRQ/RSSI/SINR as numbers)
- Network status and traffic statistics
- SMS list, send, delete, and mark-read
- Network reconnect and device reboot (admin scope)
- LTE bandlock read/write (where supported by the device)
- Scoped, named API tokens (`status:read`, `sms:read`, `sms:send`, …)
- Consistent JSON error envelope and OpenAPI docs at `/docs`
- Optional proxy support for hosts that cannot reach the router directly

One service instance manages **one configured router**. Run separate instances (different ports/configs) if you need to control multiple devices.

## Requirements

- Python 3.11+
- A Huawei LTE/5G device supported by [`huawei-lte-api`](https://github.com/Salamek/huawei-lte-api) — device and firmware compatibility is determined by that library; not every operation is available on every model.

## Configuration

Configuration is provided through environment variables, typically in a local `.env` file (see `.env.example`).

| Variable | Required | Description |
|---|---|---|
| `ROUTER_IP` | yes | Router address: an IP/hostname, or a full `http(s)://` URL |
| `ROUTER_USERNAME` | no | Router admin username (default: `admin`) |
| `ROUTER_PASSWORD` | yes | Router admin password (secret) |
| `PROXY_URL` | no | Proxy the service should use to reach the router, in standard proxy-URL form; leave empty for a direct connection |
| `BIND_HOST` | no | Interface to listen on (default: `127.0.0.1`) |
| `BIND_PORT` | no | Port to listen on (default: see `.env.example`) |
| `API_TOKENS_FILE` | yes, unless `API_TOKENS` is set inline instead | Path to the JSON file containing API tokens (see below) |
| `ROUTER_TIMEOUT_SECONDS` | no | Timeout for individual router requests |
| `LOCK_TIMEOUT_SECONDS` | no | How long callers wait if another operation is in progress |
| `SMS_RATE_LIMIT_MAX` / `SMS_RATE_LIMIT_WINDOW_SECONDS` | no | Per-token SMS send rate limit |
| `READY_PROBE_INTERVAL_SECONDS` | no | Minimum interval between readiness probes |

> **Security:** this service concentrates privileged access to a network device. Bind it to a private interface (loopback, LAN, or VPN address), restrict it with firewall rules, and put it behind TLS if it is ever reachable over an untrusted network. Never bind `0.0.0.0` on a host with a public interface. The `/docs` page is served on the same bind — keep it private too.

## Quick start

```bash
git clone --recurse-submodules <this-repo-url>   # or later: git submodule update --init
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt

cp .env.example .env                     # fill in router + proxy settings
chmod 600 .env
cp tokens.example.json tokens.json       # fill in real tokens/scopes
chmod 600 tokens.json

.venv/bin/python -m app                  # serves on BIND_HOST:BIND_PORT
```

`requirements.txt` installs the vendored `huawei-lte-api` fork under `lib/huawei-lte-api` in editable mode, so device-specific library fixes in this repository are used rather than the PyPI release.

For production, copy `systemd/huawei-router-api.service.example` to `/etc/systemd/system/` (adjust `User=`, `WorkingDirectory=`, and the paths in it), then:

```bash
sudo systemctl daemon-reload
sudo systemctl enable --now huawei-router-api
```

Restart the service after changing `.env` or `tokens.json`.

## Authentication: named tokens with scopes

API access uses named bearer tokens with scopes, defined in `tokens.json` (referenced by `API_TOKENS_FILE`; relative paths resolve against the working directory, then the project root). This lets a low-privilege client — for example an application that only needs to read and send SMS — exist alongside a fully privileged admin token.

Example token presets (see `tokens.example.json`):

| Token | Scopes |
|---|---|
| `admin` | all scopes |
| `sms-app` | `status:read`, `sms:read`, `sms:send` |
| `monitor` | `status:read` |

Generate tokens with `openssl rand -hex 32`. Each entry in `tokens.json` contains a `name`, a `scopes` list, and either a plaintext `token` or its SHA-256 `token_hash` (`printf %s "$TOKEN" | sha256sum`); plaintext tokens are hashed in memory at startup. Alternatively, tokens can be supplied inline via an `API_TOKENS` JSON environment variable, but the file takes precedence when both are set. A missing or invalid tokens file fails startup rather than running without authentication.

| Scope | Allows |
|---|---|
| `status:read` | Signal, curated device info, network status, traffic, bandlock (read) |
| `sms:read` | List/count SMS |
| `sms:send` | Send SMS (rate-limited per token) |
| `sms:manage` | Delete SMS, mark read |
| `control` | Reconnect, reboot, change LTE bandlock |
| `identifiers:read` | Device info including IMEI/IMSI/serial/MSISDN |

Missing or invalid token → `401 {"error":{"code":"unauthorized",...}}`; valid token with insufficient scope → `403 {"error":{"code":"insufficient_scope",...}}`. In Swagger UI (`/docs`), click **Authorize** and paste only the token — Swagger adds the `Bearer ` prefix. Tokens can also be sent as `X-API-Key: <token>`.

## Endpoints (`/api/v1`)

| Method & path | Scope | Description |
|---|---|---|
| `GET /health/live` | — | Process liveness (never touches the router) |
| `GET /health/ready` | any token | Router reachable from this host (probe cached/throttled) |
| `GET /device/signal` | `status:read` | RSRP/RSRQ/RSSI/SINR (parsed numbers), band, PLMN |
| `GET /device` | `status:read` | Curated device info (identifiers stripped) |
| `GET /device/basic-info` | `status:read` | Basic device info and boot time |
| `GET /device/cells` | `status:read` | Serving, neighbouring, and secondary LTE/NR cells |
| `GET /device/identifiers` | `identifiers:read` | Device info including IMEI/IMSI/ICCID/MSISDN/MACs |
| `GET /network/status` | `status:read` | Connection/SIM/WiFi/PLMN/network mode |
| `GET /monitoring/traffic` | `status:read` | Current and monthly traffic counters |
| `GET /monitoring/data-limit` | `status:read` | Monthly/daily traffic-limit settings |
| `GET /monitoring/best-position` | `status:read` | Best-signal-position feature status and last results |
| `GET /dialup/connection` | `status:read` | Dial-up connection settings and APN-retry status |
| `GET /dialup/profiles` | `status:read` | Dial-up profiles (credentials never exposed) |
| `GET /dhcp` | `status:read` | DHCP server settings and feature switches |
| `GET /dhcp/static-arp` | `identifiers:read` | Static ARP/DHCP bindings |
| `GET /hosts` | `identifiers:read` | Connected LAN hosts (whitelisted fields only) |
| `GET /sim/status` | `status:read` | SIM/PIN/SIMLock state |
| `GET /time` | `status:read` | SNTP status, servers, and timezone |
| `GET /wlan` | `status:read` | Radios and WLAN networks (keys/passwords never exposed) |
| `GET /system/update-status` | `status:read` | Firmware update component status (read-only; never triggers an update) |
| `GET /network/bands` | `status:read` | Current LTE bandlock plus device-supported bands/modes |
| `PUT /network/bands` | `control` | Change LTE bandlock (see below) |
| `POST /network/reconnect` | `control` | Drop and re-register on the network (**202**) |
| `POST /device/reboot` | `control` | Reboot the device (**202**; unreachable for a while) |
| `GET /sms?page&count&box` | `sms:read` | Normalized SMS list (`box`: 1=inbox, 2=sent, …) |
| `POST /sms` | `sms:send` | `{"to":["+1234567890"],"text":"Hello"}` → `{"status":"sent"}` |
| `DELETE /sms/{id}` | `sms:manage` | Delete one SMS |
| `POST /sms/{id}/read` | `sms:manage` | Mark one SMS read |

All errors use one envelope: `{"error":{"code":"...","message":"...","huawei_code":123}}`. Router-side failures map to `502` (unreachable / auth / upstream / not-supported), `504` (timeout), and `503` (router busy, retryable); `401` is reserved for the caller's own token.

### LTE bandlock

`GET /network/bands` decodes the device's hex band bitmask (LTE band *N* is bit `2^(N-1)`) into a human-readable list, along with the bands and network modes the device reports as supported. Availability and exact semantics vary by device/firmware.

```bash
curl -X PUT -H "Authorization: Bearer $ADMIN_TOKEN" \
  -H 'Content-Type: application/json' \
  -d '{"lte_bands":[7,20],"network_mode":"auto"}' \
  "$BASE_URL/api/v1/network/bands"
```

Omitted fields keep the device's current values (partial update); `"lte_bands":"all"` removes the lock. This is **LTE** bandlock — the upstream library exposes no NR/5G band setting. Applying a lock may briefly drop network registration; the service then drops its session and logs in again.

### Examples

```bash
export BASE_URL="http://<host>:<port>"   # where you bound the service

curl -s "$BASE_URL/health/live"

curl -s -H "Authorization: Bearer $SMS_APP_TOKEN" \
  "$BASE_URL/api/v1/sms?page=1&count=5"

curl -s -X POST -H "Authorization: Bearer $SMS_APP_TOKEN" \
  -H 'Content-Type: application/json' \
  -d '{"to":["+1234567890"],"text":"Hello"}' \
  "$BASE_URL/api/v1/sms"

curl -s -H "Authorization: Bearer $ADMIN_TOKEN" \
  "$BASE_URL/api/v1/device/signal"
```

Interactive OpenAPI documentation is available at `/docs`.

## Design notes

- **One worker, serialized access.** A `huawei-lte-api` `Connection` is stateful (CSRF tokens, cookies, login) and not thread-safe, and devices effectively allow a single admin session. `RouterService` therefore holds one lazily created connection behind a lock. Session errors trigger a fresh login; reads retry once, while SMS sends and control operations are never auto-retried (a timed-out send may already have succeeded).
- **Curated endpoints, not passthrough.** Potentially destructive upstream operations (such as factory reset or power-off) are not exposed. Reboot, reconnect, and bandlock are individual, admin-scoped actions.
- **Readiness vs. liveness.** `/health/live` only reports that the process is up. `/health/ready` additionally requires reaching the router (directly or via the configured proxy). If the route to the router is down, readiness reports `not_ready` and endpoints return `502 router_unreachable`; the service recovers by itself when connectivity returns instead of crash-looping.
- **Privacy.** SMS content and phone numbers are never logged (only the calling principal, recipient count, and message length are).

## Development

```bash
.venv/bin/pip install -r requirements-dev.txt
.venv/bin/python -m pytest -q
```

Tests use fakes — no router needed. They cover token scopes, bandlock masking/validation, the session-error retry policy (reads retry once, sends never), error mapping, and lock timeouts.

## Credits

Built on top of [`huawei-lte-api`](https://github.com/Salamek/huawei-lte-api), which provides the underlying router communication. This repository uses a fork of that library as a git submodule under `lib/huawei-lte-api` (installed in editable mode via `requirements.txt`) containing device-specific fixes and additional read endpoints; remaining device and firmware compatibility questions belong to the upstream project. This service adds the HTTP API, authentication/authorization, session management, and response normalization described above.
