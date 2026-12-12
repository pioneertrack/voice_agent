"""Read and replace credentials from the dashboard."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Request

from app.api.deps import get_ctx
from app.core.context import AppContext
from app.core.errors import UnauthorizedError
from app.core.security import secrets_equal
from app.core.settings_store import SettingsUpdate, public_settings

router = APIRouter()


def _require_operator(request: Request, ctx: AppContext) -> None:
    if ctx.settings.api_key:
        provided = request.headers.get("x-api-key", "")
        if not secrets_equal(provided, ctx.settings.api_key):
            raise UnauthorizedError("API key is missing or invalid.")
        return
    host = request.client.host if request.client else ""
    if host in {"127.0.0.1", "::1", "testclient"}:
        return
    raise UnauthorizedError("Set an operator key from this computer before changing credentials.")


@router.get("/api/settings")
def read_settings(request: Request, ctx: AppContext = Depends(get_ctx)):
    _require_operator(request, ctx)
    return _view(ctx)


@router.put("/api/settings")
def update_settings(body: SettingsUpdate, request: Request, ctx: AppContext = Depends(get_ctx)):
    _require_operator(request, ctx)
    from app.main import apply_saved_settings

    warning = apply_saved_settings(request.app, ctx, body)
    payload = _view(ctx)
    payload["saved"] = True
    payload["warning"] = warning
    return payload


def _view(ctx: AppContext) -> dict:
    return public_settings(
        ctx.settings,
        sheets_backend=getattr(ctx.sheets, "backend_name", "unknown"),
        voice_name=getattr(ctx.voice, "name", "unknown"),
    )
