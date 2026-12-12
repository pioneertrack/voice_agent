from collections.abc import Iterator

from fastapi import Depends, Request
from sqlalchemy.orm import Session

from app.core.context import AppContext
from app.core.errors import UnauthorizedError
from app.core.security import secrets_equal
from app.services.outreach.service import OutreachService


def get_ctx(request: Request) -> AppContext:
    return request.app.state.ctx


def get_session(ctx: AppContext = Depends(get_ctx)) -> Iterator[Session]:
    session = ctx.session_factory()
    try:
        yield session
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()


def require_api_key(request: Request, ctx: AppContext = Depends(get_ctx)) -> None:
    provided = request.headers.get("x-api-key", "")
    if not secrets_equal(provided, ctx.settings.api_key):
        raise UnauthorizedError("API key is missing or invalid.")


def outreach(ctx: AppContext = Depends(get_ctx)) -> OutreachService:
    return OutreachService(ctx)
