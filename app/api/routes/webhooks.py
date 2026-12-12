"""Vapi server-url webhook."""

from __future__ import annotations

import json

from fastapi import APIRouter, Depends, Request
from sqlalchemy.orm import Session

from app.api.deps import get_ctx, get_session, outreach
from app.core.context import AppContext
from app.core.errors import UnauthorizedError, ValidationFailure
from app.core.security import verify_vapi_webhook
from app.services.outreach.service import OutreachService

router = APIRouter()


@router.post("/webhooks/vapi")
async def vapi_webhook(
    request: Request,
    session: Session = Depends(get_session),
    ctx: AppContext = Depends(get_ctx),
    service: OutreachService = Depends(outreach),
):
    if not ctx.settings.vapi_webhook_secret:
        raise UnauthorizedError("VAPI_WEBHOOK_SECRET is not configured. Refusing unsigned webhook requests.")
    if not verify_vapi_webhook(
        authorization=request.headers.get("authorization"),
        vapi_secret_header=request.headers.get("x-vapi-secret"),
        expected_secret=ctx.settings.vapi_webhook_secret,
    ):
        raise UnauthorizedError("Webhook authentication failed.")
    raw = await request.body()
    try:
        payload = json.loads(raw.decode("utf-8") or "{}")
    except json.JSONDecodeError as exc:
        raise ValidationFailure("Webhook body must be JSON.") from exc
    if not isinstance(payload, dict):
        raise ValidationFailure("Webhook body must be a JSON object.")
    return service.handle_webhook(session, payload)
