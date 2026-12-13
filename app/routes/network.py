from __future__ import annotations

from fastapi import APIRouter, Depends, Request

from app.auth import Principal, require_scope
from app.config import Scope
from app.schemas import (
    BandsResponse,
    ControlResponse,
    NetworkStatusResponse,
    SetBandsRequest,
    SetBandsResponse,
    TrafficResponse,
)

router = APIRouter(prefix="/api/v1", tags=["network"])


@router.get("/network/status", response_model=NetworkStatusResponse)
def network_status(
    request: Request, _p: Principal = Depends(require_scope(Scope.STATUS_READ))
) -> NetworkStatusResponse:
    return request.app.state.router_service.get_network_status()


@router.get("/monitoring/traffic", response_model=TrafficResponse)
def traffic(request: Request, _p: Principal = Depends(require_scope(Scope.STATUS_READ))) -> TrafficResponse:
    return request.app.state.router_service.get_traffic()


@router.post("/network/reconnect", response_model=ControlResponse, status_code=202)
def reconnect(request: Request, _p: Principal = Depends(require_scope(Scope.CONTROL))) -> ControlResponse:
    return request.app.state.router_service.reconnect()


@router.get("/network/bands", response_model=BandsResponse)
def get_bands(request: Request, _p: Principal = Depends(require_scope(Scope.STATUS_READ))) -> BandsResponse:
    return request.app.state.router_service.get_bands()


@router.put("/network/bands", response_model=SetBandsResponse)
def set_bands(
    body: SetBandsRequest,
    request: Request,
    _p: Principal = Depends(require_scope(Scope.CONTROL)),
) -> SetBandsResponse:
    return request.app.state.router_service.set_bands(
        network_mode_name=body.network_mode,
        lte_bands=body.lte_bands,
    )
