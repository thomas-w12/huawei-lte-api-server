from __future__ import annotations

import hashlib
import json
from enum import StrEnum
from pathlib import Path

from pydantic import BaseModel, Field, SecretStr, ValidationError, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Scope(StrEnum):
    STATUS_READ = "status:read"
    SMS_READ = "sms:read"
    SMS_SEND = "sms:send"
    SMS_MANAGE = "sms:manage"
    CONTROL = "control"
    IDENTIFIERS_READ = "identifiers:read"


ALL_SCOPES = frozenset(Scope)


def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


class ApiTokenConfig(BaseModel):
    """One named API token. Store ``token_hash`` (sha256 hex) in production;
    a plaintext ``token`` is accepted for local convenience and hashed at load.
    Generate one with:  printf %s "$TOKEN" | sha256sum
    """

    name: str
    scopes: list[Scope]
    token_hash: str | None = None
    token: str | None = None

    @model_validator(mode="after")
    def _require_exactly_one_secret(self) -> ApiTokenConfig:
        if bool(self.token_hash) == bool(self.token):
            raise ValueError("exactly one of token_hash / token must be set")
        if self.token:
            self.token_hash = hash_token(self.token)
            self.token = None
        return self


def _resolve_tokens_path(value: str) -> Path:
    """Resolve API_TOKENS_FILE: absolute as-is; relative first against the
    current working directory, then against the project root (parent of app/)."""
    candidate = Path(value).expanduser()
    if candidate.is_absolute():
        return candidate
    cwd_candidate = Path.cwd() / candidate
    if cwd_candidate.exists():
        return cwd_candidate
    return Path(__file__).resolve().parents[1] / candidate


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    # Router access (consumed only by RouterService, never exposed via API)
    router_ip: str = "192.168.8.1"
    router_username: str = "admin"
    router_password: SecretStr = SecretStr("")
    proxy_url: str | None = None  # e.g. socks5h://127.0.0.1:25344; empty = direct
    router_timeout_seconds: float = 10.0
    lock_timeout_seconds: float = 10.0

    # API tokens. Preferred: a tokens.json file referenced by API_TOKENS_FILE
    # (see tokens.example.json; keep the real file chmod 600 and gitignored).
    # Inline JSON via API_TOKENS still works, but the file takes precedence.
    api_tokens_file: str | None = None
    api_tokens: list[ApiTokenConfig] = Field(default_factory=list)

    # Service bind (set to your VPN/LAN IP in production, never 0.0.0.0 on a public host)
    bind_host: str = "127.0.0.1"
    bind_port: int = 18765  # 8765 was already taken on the target VPS

    # SMS send rate limit per principal (sliding window)
    sms_rate_limit_max: int = 5
    sms_rate_limit_window_seconds: float = 60.0

    # Readiness probe cache: don't hammer a dead tunnel/router more often than this
    ready_probe_interval_seconds: float = 5.0

    @field_validator("proxy_url", "api_tokens_file", mode="before")
    @classmethod
    def _empty_is_none(cls, v: object) -> object:
        return None if v == "" else v

    @model_validator(mode="after")
    def _load_tokens_from_file(self) -> Settings:
        if not self.api_tokens_file:
            return self
        path = _resolve_tokens_path(self.api_tokens_file)
        if not path.is_file():
            raise ValueError(f"API_TOKENS_FILE not found: {path}")
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
        except json.JSONDecodeError as exc:
            raise ValueError(f"API_TOKENS_FILE {path} is not valid JSON: {exc.msg}") from exc
        if not isinstance(raw, list):
            raise ValueError(f"API_TOKENS_FILE {path} must contain a JSON list of token objects")
        tokens: list[ApiTokenConfig] = []
        for index, item in enumerate(raw):
            try:
                tokens.append(ApiTokenConfig.model_validate(item))
            except ValidationError as exc:
                # Report location only -- never echo entry contents (secrets).
                fields = sorted({".".join(str(p) for p in err["loc"]) for err in exc.errors()})
                raise ValueError(
                    f"invalid token entry #{index} in {path} (fields: {', '.join(fields) or '?'})"
                ) from None
        self.api_tokens = tokens
        return self

    @field_validator("api_tokens", mode="before")
    @classmethod
    def _parse_tokens_json(cls, v: object) -> object:
        if v is None or v == "":
            return []
        if isinstance(v, str):
            return json.loads(v)
        return v

    @property
    def router_url(self) -> str:
        ip = self.router_ip
        return ip if ip.startswith(("http://", "https://")) else f"http://{ip}"

    @property
    def token_hash_to_config(self) -> dict[str, ApiTokenConfig]:
        return {t.token_hash: t for t in self.api_tokens if t.token_hash}
