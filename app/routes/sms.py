from __future__ import annotations

import logging

from fastapi import APIRouter, Depends, Query, Request

from app.auth import Principal, require_scope
from app.config import Scope
from app.schemas import SendSmsRequest, SendSmsResponse, SmsActionResponse, SmsListResponse

_LOGGER = logging.getLogger(__name__)

router = APIRouter(prefix="/api/v1/sms", tags=["sms"])


@router.get("", response_model=SmsListResponse)
def list_sms(
    request: Request,
    page: int = Query(1, ge=1),
    count: int = Query(20, ge=1, le=50),
    box: int = Query(1, ge=1, le=10, description="1=local inbox, 2=local sent, ... (BoxTypeEnum value)"),
    _p: Principal = Depends(require_scope(Scope.SMS_READ)),
) -> SmsListResponse:
    return request.app.state.router_service.list_sms(page=page, count=count, box=box)


@router.post("", response_model=SendSmsResponse)
def send_sms(
    body: SendSmsRequest,
    request: Request,
    principal: Principal = Depends(require_scope(Scope.SMS_SEND)),
) -> SendSmsResponse:
    service = request.app.state.router_service
    service.sms_limiter.check_and_record(principal.name)
    _LOGGER.info("sms send by principal=%s recipients=%d chars=%d", principal.name, len(body.to), len(body.text))
    return service.send_sms(recipients=body.to, text=body.text)


@router.delete("/{sms_id}", response_model=SmsActionResponse)
def delete_sms(
    sms_id: int,
    request: Request,
    _p: Principal = Depends(require_scope(Scope.SMS_MANAGE)),
) -> SmsActionResponse:
    return request.app.state.router_service.delete_sms(sms_id)


@router.post("/{sms_id}/read", response_model=SmsActionResponse)
def mark_read(
    sms_id: int,
    request: Request,
    _p: Principal = Depends(require_scope(Scope.SMS_MANAGE)),
) -> SmsActionResponse:
    return request.app.state.router_service.mark_sms_read(sms_id)
