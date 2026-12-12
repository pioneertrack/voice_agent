"""FastAPI application factory."""

from __future__ import annotations

import uuid
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy import create_engine, text
from sqlalchemy.orm import sessionmaker

from app.api.routes.outreach import router as outreach_router
from app.api.routes.settings import router as settings_router
from app.api.routes.webhooks import router as webhook_router
from app.core.clock import Clock
from app.core.config import Settings, get_settings
from app.core.context import AppContext
from app.core.errors import AppError
from app.core.logging import configure_logging, get_logger, request_id_var
from app.core.security import redact
from app.core.settings_store import SettingsUpdate, build_settings, refresh_secret_cache, write_env
from app.models.base import Base
from app.services.outreach.service import OutreachService, seed_demo_technicians
from app.services.sheets.google_sheets import GoogleSheetsService, UnconfiguredSheets
from app.services.sheets.memory import MemorySheetsService
from app.services.voice.demo import DemoVoiceProvider
from app.services.voice.vapi import VapiVoiceProvider

logger = get_logger(__name__)
STATIC_DIR = Path(__file__).resolve().parent / "dashboard" / "static"


def create_app(
    settings: Settings | None = None,
    *,
    sheets=None,
    voice=None,
    clock: Clock | None = None,
    env_path: Path | None = None,
    secrets_dir: Path | None = None,
) -> FastAPI:
    settings = settings or get_settings()
    _prepare_sqlite(settings.database_url)
    secret_values: list[str] = []
    refresh_secret_cache(secret_values, settings)
    configure_logging(settings.log_level, lambda message: redact(message, secret_values))
    engine = create_engine(settings.database_url, future=True, connect_args=_sqlite_args(settings.database_url))
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, expire_on_commit=False, future=True)
    resolved_sheets = sheets if sheets is not None else _build_sheets(settings)
    resolved_voice = voice if voice is not None else _build_voice(settings)
    ctx = AppContext(
        settings=settings,
        session_factory=factory,
        sheets=resolved_sheets,
        voice=resolved_voice,
        clock=clock or Clock(),
    )
    with factory() as session:
        _purge_excerpts(session, ctx)
        if getattr(resolved_sheets, "backend_name", "") == "google":
            try:
                resolved_sheets.ensure_headers()
                OutreachService(ctx).sync_contacts(session)
            except Exception as exc:
                session.rollback()
                logger.warning("spreadsheet bootstrap skipped: %s", exc)
        if settings.demo_mode:
            seed_demo_technicians(session, ctx)
        session.commit()

    app = FastAPI(title=settings.app_name, version="0.1.0")
    app.state.ctx = ctx
    app.state.secret_values = secret_values
    app.state.env_path = env_path or Path(".env")
    app.state.secrets_dir = secrets_dir or Path("secrets")
    app.include_router(webhook_router)
    app.include_router(outreach_router)
    app.include_router(settings_router)
    if STATIC_DIR.is_dir():
        app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")

    @app.middleware("http")
    async def correlation(request: Request, call_next):
        request_id = request.headers.get("x-request-id") or str(uuid.uuid4())
        token = request_id_var.set(request_id)
        try:
            if request.url.path.startswith("/api/") and not _allow_request(ctx, request):
                return JSONResponse(
                    status_code=429,
                    content={
                        "error": {
                            "code": "rate_limited",
                            "message": "Too many requests.",
                            "details": {},
                        }
                    },
                )
            response = await call_next(request)
            response.headers["X-Request-ID"] = request_id
            response.headers["X-Content-Type-Options"] = "nosniff"
            response.headers["X-Frame-Options"] = "DENY"
            return response
        finally:
            request_id_var.reset(token)

    @app.get("/health")
    def health(request: Request):
        live = request.app.state.ctx
        live_settings = live.settings
        problems = live_settings.configuration_problems()
        database = "ok"
        try:
            with engine.connect() as connection:
                connection.execute(text("SELECT 1"))
        except Exception:
            database = "error"
            problems.append("Database check failed.")
        sheets_name = getattr(live.sheets, "backend_name", "unknown")
        status = "ok" if database == "ok" and not problems else "degraded"
        return {
            "status": status,
            "demo_mode": live_settings.demo_mode,
            "real_calls_armed": (
                live_settings.allow_real_calls and not live_settings.demo_mode and live_settings.vapi_configured
            ),
            "sheets": sheets_name,
            "vapi_configured": live_settings.vapi_configured,
            "database": database,
            "problems": problems,
        }

    @app.get("/")
    def dashboard_page():
        return FileResponse(STATIC_DIR / "index.html")

    @app.exception_handler(AppError)
    async def app_error_handler(_request: Request, exc: AppError):
        return JSONResponse(
            status_code=exc.status_code,
            content={"error": {"code": exc.code, "message": exc.message, "details": exc.details}},
        )

    @app.exception_handler(RequestValidationError)
    async def validation_handler(_request: Request, exc: RequestValidationError):
        return JSONResponse(
            status_code=422,
            content={
                "error": {
                    "code": "validation_error",
                    "message": "Request validation failed.",
                    "details": {"errors": exc.errors()},
                }
            },
        )

    logger.info(
        "application started demo_mode=%s sheets=%s",
        settings.demo_mode,
        getattr(resolved_sheets, "backend_name", "unknown"),
    )
    return app


_HITS: dict[str, list[float]] = {}


def _allow_request(ctx: AppContext, request: Request) -> bool:
    import time

    limit = ctx.settings.rate_limit_per_minute
    if limit <= 0 or request.url.path.startswith("/webhooks/"):
        return True
    now = time.monotonic()
    key = request.client.host if request.client else "local"
    window = [stamp for stamp in _HITS.get(key, []) if now - stamp < 60]
    if len(window) >= limit:
        _HITS[key] = window
        return False
    window.append(now)
    _HITS[key] = window
    return True


def _build_sheets(settings: Settings):
    if settings.demo_mode:
        return MemorySheetsService()
    if settings.sheets_configured:
        return GoogleSheetsService(settings)
    return UnconfiguredSheets()


def _build_voice(settings: Settings):
    if settings.demo_mode or not settings.allow_real_calls:
        return DemoVoiceProvider()
    return VapiVoiceProvider(settings)


def _prepare_sqlite(url: str) -> None:
    if not url.startswith("sqlite"):
        return
    path_text = url.split("sqlite:///", 1)[-1]
    if not path_text or path_text == ":memory:":
        return
    Path(path_text).parent.mkdir(parents=True, exist_ok=True)


def _sqlite_args(url: str) -> dict:
    if url.startswith("sqlite"):
        return {"check_same_thread": False}
    return {}


def _purge_excerpts(session, ctx: AppContext) -> None:
    hours = ctx.settings.transcript_retention_hours
    if hours <= 0:
        return
    from datetime import timedelta

    from sqlalchemy import update

    from app.models.entities import AvailabilityResultRow

    cutoff = ctx.clock.now() - timedelta(hours=hours)
    session.execute(
        update(AvailabilityResultRow).where(AvailabilityResultRow.created_at < cutoff).values(evidence_excerpt=None)
    )


def service_for(ctx: AppContext) -> OutreachService:
    return OutreachService(ctx)


def apply_saved_settings(app: FastAPI, ctx: AppContext, patch: SettingsUpdate) -> str | None:
    """Write credentials, then swap the live voice and spreadsheet clients."""
    updated = build_settings(ctx.settings, patch, secrets_dir=app.state.secrets_dir)
    write_env(app.state.env_path, updated)
    ctx.settings = updated
    ctx.sheets = _build_sheets(updated)
    ctx.voice = _build_voice(updated)
    refresh_secret_cache(app.state.secret_values, updated)
    if updated.demo_mode:
        with ctx.session_factory() as session:
            seed_demo_technicians(session, ctx)
            session.commit()
        return "Credentials saved. Demonstration mode is still on, so no phone call will be placed."
    if getattr(ctx.sheets, "backend_name", "") == "google":
        try:
            ctx.sheets.ensure_headers()
            with ctx.session_factory() as session:
                OutreachService(ctx).sync_contacts(session)
        except Exception as exc:
            return "Credentials saved. Google Sheets could not be opened: " + _safe_warning(exc)
        return "Credentials saved. Technician rows were read from Google Sheets."
    return "Credentials saved. Add the spreadsheet id and service-account JSON to publish results."


def _safe_warning(exc: Exception) -> str:
    text = str(exc).replace("\n", " ")
    lowered = text.lower()
    if "private key" in lowered or "private_key" in lowered:
        return "the service account was rejected."
    return text[:300]
