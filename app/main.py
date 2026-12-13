from __future__ import annotations

import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

from app.config import Settings
from app.errors import RateLimitedError, RouterError
from app.routes import device, health, network, sms, system
from app.service import RouterService

_LOGGER = logging.getLogger(__name__)


def _error_body(code: str, message: str, **extra: object) -> dict:
    error: dict[str, object] = {"code": code, "message": message}
    error.update({k: v for k, v in extra.items() if v is not None})
    return {"error": error}


def create_app(settings: Settings | None = None, router_service: RouterService | None = None) -> FastAPI:
    settings = settings or Settings()

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        app.state.settings = settings
        app.state.router_service = router_service or RouterService(settings)
        if not settings.api_tokens:
            _LOGGER.warning("no API tokens configured (API_TOKENS); all authenticated endpoints will reject calls")
        if not settings.router_password.get_secret_value():
            _LOGGER.warning("ROUTER_PASSWORD is empty; router calls will fail authentication")
        yield
        app.state.router_service.close()

    app = FastAPI(title="Huawei LTE Router API", version="1.0.0", lifespan=lifespan)
    app.state.settings = settings
    app.state.router_service = router_service or RouterService(settings)

    @app.exception_handler(RouterError)
    async def router_error_handler(_request: Request, exc: RouterError) -> JSONResponse:
        return JSONResponse(
            status_code=exc.http_status,
            content=_error_body(exc.code, exc.message, huawei_code=exc.huawei_code),
        )

    @app.exception_handler(RateLimitedError)
    async def rate_limit_handler(_request: Request, exc: RateLimitedError) -> JSONResponse:
        return JSONResponse(status_code=exc.http_status, content=_error_body(exc.code, exc.message))

    @app.exception_handler(StarletteHTTPException)
    async def http_error_handler(_request: Request, exc: StarletteHTTPException) -> JSONResponse:
        code = {401: "unauthorized", 403: "insufficient_scope", 404: "not_found"}.get(exc.status_code, "http_error")
        headers = dict(exc.headers or {})
        return JSONResponse(
            status_code=exc.status_code,
            content=_error_body(code, str(exc.detail)),
            headers=headers,
        )

    @app.exception_handler(RequestValidationError)
    async def validation_handler(_request: Request, exc: RequestValidationError) -> JSONResponse:
        return JSONResponse(
            status_code=422,
            content=_error_body("validation_error", "request validation failed", details=jsonable_encoder(exc.errors())),
        )

    app.include_router(health.router)
    app.include_router(device.router)
    app.include_router(network.router)
    app.include_router(sms.router)
    app.include_router(system.router)
    return app


app = create_app()


def main() -> None:
    import uvicorn

    settings = Settings()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    _LOGGER.info("starting Huawei router API on %s:%s (workers=1 required)", settings.bind_host, settings.bind_port)
    uvicorn.run(app, host=settings.bind_host, port=settings.bind_port, workers=1, log_level="info")


if __name__ == "__main__":
    main()
