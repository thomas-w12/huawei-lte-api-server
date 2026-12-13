from __future__ import annotations

import hashlib
import secrets
from dataclasses import dataclass

from fastapi import Depends, HTTPException, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from app.config import Scope, Settings

# Declaring a real HTTPBearer security scheme is what makes FastAPI emit a
# `bearerAuth` entry in /openapi.json, which is in turn what makes Swagger UI
# render the "Authorize" button on /docs. auto_error=False keeps our own
# 401 envelope (HTTPBearer would otherwise raise its default 403 detail body).
bearer_scheme = HTTPBearer(
    auto_error=False,
    scheme_name="bearerAuth",
    description=(
        "Scoped API token (admin / sms-app / monitor). Paste ONLY the token — "
        "Swagger adds the 'Bearer ' prefix automatically."
    ),
)


@dataclass(frozen=True)
class Principal:
    name: str
    scopes: frozenset[Scope]

    def has(self, scope: Scope) -> bool:
        return scope in self.scopes


def _normalize_token(token: str | None) -> str | None:
    if not token:
        return None
    token = token.strip()
    # Tolerate a pasted "Bearer <token>" even inside Swagger's Authorize box.
    if token.lower().startswith("bearer "):
        token = token[7:].strip()
    return token or None


def _extract_token(
    request: Request,
    credentials: HTTPAuthorizationCredentials | None = None,
) -> str | None:
    if credentials is not None:
        normalized = _normalize_token(credentials.credentials)
        if normalized:
            return normalized
    api_key = request.headers.get("x-api-key")
    return _normalize_token(api_key)


def authenticate(
    request: Request,
    credentials: HTTPAuthorizationCredentials | None = None,
) -> Principal:
    settings: Settings = request.app.state.settings
    token = _extract_token(request, credentials)
    if not token:
        raise HTTPException(status_code=401, detail="missing bearer token", headers={"WWW-Authenticate": "Bearer"})
    digest = hashlib.sha256(token.encode()).hexdigest()
    config = settings.token_hash_to_config.get(digest)
    if config is None or not config.token_hash or not secrets.compare_digest(config.token_hash, digest):
        raise HTTPException(status_code=401, detail="invalid token", headers={"WWW-Authenticate": "Bearer"})
    return Principal(name=config.name, scopes=frozenset(config.scopes))


def require_scope(*scopes: Scope):
    """Dependency factory: authenticate, then require all given scopes."""

    def dependency(
        request: Request,
        credentials: HTTPAuthorizationCredentials | None = Depends(bearer_scheme),
    ) -> Principal:
        principal = authenticate(request, credentials)
        missing = [s.value for s in scopes if not principal.has(s)]
        if missing:
            raise HTTPException(
                status_code=403,
                detail=f"insufficient scope: requires {', '.join(missing)}",
                headers={"X-Required-Scope": ", ".join(missing)},
            )
        return principal

    return dependency


def any_authenticated(
    request: Request,
    credentials: HTTPAuthorizationCredentials | None = Depends(bearer_scheme),
) -> Principal:
    return authenticate(request, credentials)
