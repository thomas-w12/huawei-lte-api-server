from __future__ import annotations

import json

import pytest
from pydantic import ValidationError

from app.config import Settings


def write_tokens(path, entries):
    path.write_text(json.dumps(entries))


def test_loads_tokens_from_file(tmp_path):
    tokens_file = tmp_path / "tokens.json"
    write_tokens(
        tokens_file,
        [
            {"name": "admin", "token": "admin-secret", "scopes": ["status:read", "control"]},
            {"name": "hashed", "token_hash": "0" * 64, "scopes": ["sms:read"]},
        ],
    )
    settings = Settings(_env_file=None, router_password="x", api_tokens_file=str(tokens_file))
    assert [t.name for t in settings.api_tokens] == ["admin", "hashed"]
    admin = settings.api_tokens[0]
    assert admin.token is None  # plaintext hashed at load, not retained
    assert admin.token_hash and len(admin.token_hash) == 64
    assert "admin" in settings.token_hash_to_config[admin.token_hash].name


def test_relative_tokens_file_resolves_against_cwd(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    write_tokens(tmp_path / "tokens.json", [{"name": "admin", "token": "t", "scopes": ["status:read"]}])
    settings = Settings(_env_file=None, router_password="x", api_tokens_file="tokens.json")
    assert settings.api_tokens[0].name == "admin"


def test_tokens_file_takes_precedence_over_inline(tmp_path):
    tokens_file = tmp_path / "tokens.json"
    write_tokens(tokens_file, [{"name": "from-file", "token": "t", "scopes": ["status:read"]}])
    settings = Settings(
        _env_file=None,
        router_password="x",
        api_tokens_file=str(tokens_file),
        api_tokens=[{"name": "inline", "token": "t", "scopes": ["status:read"]}],
    )
    assert [t.name for t in settings.api_tokens] == ["from-file"]


def test_missing_tokens_file_fails_startup(tmp_path):
    with pytest.raises(ValidationError, match="API_TOKENS_FILE not found"):
        Settings(_env_file=None, router_password="x", api_tokens_file=str(tmp_path / "nope.json"))


def test_invalid_json_tokens_file_fails_startup(tmp_path):
    tokens_file = tmp_path / "tokens.json"
    tokens_file.write_text("{not json")
    with pytest.raises(ValidationError, match="not valid JSON"):
        Settings(_env_file=None, router_password="x", api_tokens_file=str(tokens_file))


def test_invalid_entry_fails_without_echoing_secret(tmp_path):
    tokens_file = tmp_path / "tokens.json"
    write_tokens(tokens_file, [{"name": "bad", "token": "s3cr3t-value", "scopes": ["nope:scope"]}])
    with pytest.raises(ValidationError) as excinfo:
        Settings(_env_file=None, router_password="x", api_tokens_file=str(tokens_file))
    assert "s3cr3t-value" not in str(excinfo.value)
