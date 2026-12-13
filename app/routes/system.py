from __future__ import annotations

from fastapi import APIRouter, Depends, Request

from app.auth import Principal, require_scope
from app.config import Scope
from app.schemas import (
    DhcpResponse,
    DialupConnectionResponse,
    DialupProfilesResponse,
    HostsResponse,
    SimStatusResponse,
    StaticArpResponse,
    TimeResponse,
    UpdateStatusResponse,
    WlanInfoResponse,
)

router = APIRouter(prefix="/api/v1", tags=["system"])


@router.get("/hosts", response_model=HostsResponse)
def hosts(request: Request, _p: Principal = Depends(require_scope(Scope.IDENTIFIERS_READ))) -> HostsResponse:
    return request.app.state.router_service.get_hosts()


@router.get("/dhcp", response_model=DhcpResponse)
def dhcp(request: Request, _p: Principal = Depends(require_scope(Scope.STATUS_READ))) -> DhcpResponse:
    return request.app.state.router_service.get_dhcp()


@router.get("/dhcp/static-arp", response_model=StaticArpResponse)
def dhcp_static_arp(
    request: Request, _p: Principal = Depends(require_scope(Scope.IDENTIFIERS_READ))
) -> StaticArpResponse:
    return request.app.state.router_service.get_static_arp()


@router.get("/sim/status", response_model=SimStatusResponse)
def sim_status(request: Request, _p: Principal = Depends(require_scope(Scope.STATUS_READ))) -> SimStatusResponse:
    return request.app.state.router_service.get_sim_status()


@router.get("/time", response_model=TimeResponse)
def time_info(request: Request, _p: Principal = Depends(require_scope(Scope.STATUS_READ))) -> TimeResponse:
    return request.app.state.router_service.get_time()


@router.get("/wlan", response_model=WlanInfoResponse)
def wlan_info(request: Request, _p: Principal = Depends(require_scope(Scope.STATUS_READ))) -> WlanInfoResponse:
    return request.app.state.router_service.get_wlan_info()


@router.get("/dialup/connection", response_model=DialupConnectionResponse)
def dialup_connection(
    request: Request, _p: Principal = Depends(require_scope(Scope.STATUS_READ))
) -> DialupConnectionResponse:
    return request.app.state.router_service.get_dialup_connection()


@router.get("/dialup/profiles", response_model=DialupProfilesResponse)
def dialup_profiles(
    request: Request, _p: Principal = Depends(require_scope(Scope.STATUS_READ))
) -> DialupProfilesResponse:
    return request.app.state.router_service.get_dialup_profiles()


@router.get("/system/update-status", response_model=UpdateStatusResponse)
def update_status(
    request: Request, _p: Principal = Depends(require_scope(Scope.STATUS_READ))
) -> UpdateStatusResponse:
    return request.app.state.router_service.get_update_status()
