from __future__ import annotations

from fastapi import APIRouter, Depends, Request

from app.auth import Principal, require_scope
from app.config import Scope
from app.schemas import BasicInfoResponse, CellsResponse, ControlResponse, DeviceInfoResponse, SignalResponse

router = APIRouter(prefix="/api/v1/device", tags=["device"])


@router.get("/signal", response_model=SignalResponse)
def signal(request: Request, _p: Principal = Depends(require_scope(Scope.STATUS_READ))) -> SignalResponse:
    return request.app.state.router_service.get_signal()


@router.get("", response_model=DeviceInfoResponse, response_model_exclude_none=True)
def device_info(request: Request, _p: Principal = Depends(require_scope(Scope.STATUS_READ))) -> DeviceInfoResponse:
    """Curated device info; identifier fields are omitted entirely at this scope."""
    return request.app.state.router_service.get_device_info(include_identifiers=False)


@router.get("/identifiers", response_model=DeviceInfoResponse)
def device_identifiers(
    request: Request, _p: Principal = Depends(require_scope(Scope.IDENTIFIERS_READ))
) -> DeviceInfoResponse:
    return request.app.state.router_service.get_device_info(include_identifiers=True)


@router.get("/basic-info", response_model=BasicInfoResponse)
def basic_info(request: Request, _p: Principal = Depends(require_scope(Scope.STATUS_READ))) -> BasicInfoResponse:
    return request.app.state.router_service.get_basic_info()


@router.get("/cells", response_model=CellsResponse)
def cells(request: Request, _p: Principal = Depends(require_scope(Scope.STATUS_READ))) -> CellsResponse:
    return request.app.state.router_service.get_cells()


@router.post("/reboot", response_model=ControlResponse, status_code=202)
def reboot(request: Request, _p: Principal = Depends(require_scope(Scope.CONTROL))) -> ControlResponse:
    return request.app.state.router_service.reboot()
