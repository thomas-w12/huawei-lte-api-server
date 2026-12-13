from __future__ import annotations

from fastapi import APIRouter, Depends, Request

from app.auth import Principal, any_authenticated
from app.schemas import HealthResponse, ReadyResponse

router = APIRouter(tags=["health"])


@router.get("/health/live", response_model=HealthResponse)
def live() -> HealthResponse:
    return HealthResponse(status="ok")


@router.get("/health/ready", response_model=ReadyResponse)
def ready(request: Request, _principal: Principal = Depends(any_authenticated)) -> ReadyResponse:
    reachable = request.app.state.router_service.ready()
    return ReadyResponse(status="ready" if reachable else "not_ready", router_reachable=reachable)
