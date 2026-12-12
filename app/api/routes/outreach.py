"""Authenticated outreach routes and the read-only dashboard payload."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Request
from sqlalchemy.orm import Session

from app.api.deps import get_ctx, get_session, outreach, require_api_key
from app.api.present import call_out, campaign_counts, campaign_out, technician_out
from app.core.context import AppContext
from app.core.errors import NotFoundError, UnauthorizedError
from app.core.security import secrets_equal
from app.repositories import store
from app.schemas.api import (
    CampaignCreate,
    CampaignOut,
    CampaignStart,
    DashboardResponse,
    RetryResult,
    ReviewRequest,
)
from app.schemas.enums import CallStatus
from app.services.demo.catalog import build_demo_message
from app.services.outreach.service import OutreachService

router = APIRouter()


@router.get("/api/technicians")
def list_technicians(
    session: Session = Depends(get_session),
    _: None = Depends(require_api_key),
):
    return [technician_out(item, include_email=True) for item in store.list_technicians(session)]


@router.post("/api/technicians/sync")
def sync_technicians(
    session: Session = Depends(get_session),
    service: OutreachService = Depends(outreach),
    _: None = Depends(require_api_key),
):
    return service.sync_contacts(session)


@router.post("/api/campaigns", response_model=CampaignOut)
def create_campaign(
    body: CampaignCreate,
    session: Session = Depends(get_session),
    service: OutreachService = Depends(outreach),
    _: None = Depends(require_api_key),
):
    campaign = service.create_campaign(session, body)
    return _campaign(session, campaign.id)


@router.get("/api/campaigns", response_model=list[CampaignOut])
def list_campaigns(request: Request, session: Session = Depends(get_session), ctx: AppContext = Depends(get_ctx)):
    _require_read(request, ctx)
    return [_campaign(session, campaign.id) for campaign in store.list_campaigns(session)]


@router.get("/api/campaigns/{campaign_id}", response_model=CampaignOut)
def get_campaign(
    campaign_id: str,
    request: Request,
    session: Session = Depends(get_session),
    ctx: AppContext = Depends(get_ctx),
):
    _require_read(request, ctx)
    if store.get_campaign(session, campaign_id) is None:
        raise NotFoundError("Campaign not found.")
    return _campaign(session, campaign_id)


@router.post("/api/campaigns/{campaign_id}/start")
def start_campaign(
    campaign_id: str,
    body: CampaignStart,
    session: Session = Depends(get_session),
    service: OutreachService = Depends(outreach),
    _: None = Depends(require_api_key),
):
    return service.start_campaign(session, campaign_id, confirm_real_calls=body.confirm_real_calls)


@router.post("/api/calls/{call_id}/retry", response_model=RetryResult)
def retry_call(
    call_id: str,
    session: Session = Depends(get_session),
    service: OutreachService = Depends(outreach),
    _: None = Depends(require_api_key),
):
    replacement = service.retry_call(session, call_id)
    return RetryResult(
        call_id=replacement.id,
        previous_call_id=call_id,
        attempt_number=replacement.attempt_number,
        status=replacement.status,
        simulated=replacement.is_simulated,
    )


@router.get("/api/calls/{call_id}")
def get_call(
    call_id: str,
    session: Session = Depends(get_session),
    _: None = Depends(require_api_key),
):
    call = store.get_call(session, call_id)
    if call is None:
        raise NotFoundError("Call not found.")
    technician = store.get_technician(session, call.technician_id)
    result = store.result_for_call(session, call.id)
    return call_out(
        call,
        technician_name=technician.name if technician else None,
        result=result,
        include_evidence=True,
    )


@router.post("/api/results/{result_id}/review")
def review_result(
    result_id: str,
    body: ReviewRequest,
    session: Session = Depends(get_session),
    service: OutreachService = Depends(outreach),
    _: None = Depends(require_api_key),
):
    result = service.review_result(session, result_id, body)
    from app.api.present import result_out

    return result_out(result, include_evidence=True)


@router.post("/api/sync/sheets")
def sync_sheets(
    session: Session = Depends(get_session),
    service: OutreachService = Depends(outreach),
    _: None = Depends(require_api_key),
):
    return service.sync_pending(session)


@router.get("/api/dashboard", response_model=DashboardResponse)
def dashboard(
    request: Request,
    session: Session = Depends(get_session),
    ctx: AppContext = Depends(get_ctx),
    campaign_id: str | None = None,
    call_status: str | None = None,
    availability_status: str | None = None,
    q: str | None = None,
):
    _require_read(request, ctx)
    technicians = store.list_technicians(session)
    calls = store.recent_calls(session, limit=200)
    if campaign_id:
        targets = set(store.campaign_targets(session, campaign_id))
        technicians = [item for item in technicians if item.technician_id in targets]
        calls = [item for item in calls if item.campaign_id == campaign_id]
    if call_status:
        calls = [item for item in calls if item.status == call_status]
        visible = {item.technician_id for item in calls}
        technicians = [item for item in technicians if item.technician_id in visible or item.call_status == call_status]
    if availability_status:
        technicians = [item for item in technicians if item.availability_status == availability_status]
    if q:
        needle = q.strip().lower()
        technicians = [
            item for item in technicians if needle in item.name.lower() or needle in item.technician_id.lower()
        ]
        allowed = {item.technician_id for item in technicians}
        calls = [item for item in calls if item.technician_id in allowed]
    names = {item.technician_id: item.name for item in store.list_technicians(session)}
    activity = []
    for call in calls[:20]:
        activity.append(
            call_out(
                call,
                technician_name=names.get(call.technician_id),
                result=store.result_for_call(session, call.id),
                include_evidence=False,
            )
        )
    confirmed = sum(1 for item in technicians if item.availability_status == "confirmed")
    return DashboardResponse(
        mode=_mode(ctx),
        totals={
            "technicians": len(technicians),
            "calls_initiated": sum(1 for call in calls if call.status != CallStatus.PENDING.value),
            "calls_completed": sum(1 for call in calls if call.status == CallStatus.COMPLETED.value),
            "calls_unanswered": sum(1 for call in calls if call.status == CallStatus.UNANSWERED.value),
            "calls_failed": sum(1 for call in calls if call.status == CallStatus.FAILED.value),
            "calls_busy": sum(1 for call in calls if call.status == CallStatus.BUSY.value),
            "confirmed_available": confirmed,
            "unavailable": sum(1 for item in technicians if item.availability_status == "unavailable"),
            "callbacks": sum(1 for item in technicians if item.availability_status == "callback_requested"),
            "manual_review": sum(1 for item in technicians if item.manual_review_required),
            "sync_failures": sum(1 for item in technicians if item.sheets_sync_status == "failed"),
        },
        technicians=[
            technician_out(
                item,
                include_email=False,
                latest_result_id=_latest_result_id(session, item.technician_id),
            )
            for item in technicians
        ],
        activity=activity,
        campaigns=[_campaign(session, campaign.id) for campaign in store.list_campaigns(session)],
        sync_failures=[
            {
                "technician_id": item.technician_id,
                "name": item.name,
                "last_error": item.last_error,
                "sheets_sync_status": item.sheets_sync_status,
            }
            for item in technicians
            if item.sheets_sync_status == "failed" or item.last_error
        ],
    )


@router.post("/api/demo/run")
def run_demo(
    session: Session = Depends(get_session),
    service: OutreachService = Depends(outreach),
    _: None = Depends(require_api_key),
):
    from app.schemas.api import CampaignCreate

    campaign = service.create_campaign(session, CampaignCreate(name="Demonstration outreach", simulate=True))
    return service.start_campaign(session, campaign.id, confirm_real_calls=False)


@router.post("/api/demo/replay")
def replay_demo(
    body: dict,
    session: Session = Depends(get_session),
    service: OutreachService = Depends(outreach),
    _: None = Depends(require_api_key),
):
    call_id = str(body.get("call_id") or "")
    if not call_id:
        raise NotFoundError("call_id is required.")
    return service.replay_demo(session, call_id)


@router.get("/api/demo/sheet")
def demo_sheet(request: Request, ctx: AppContext = Depends(get_ctx)):
    _require_read(request, ctx)
    snapshot = getattr(ctx.sheets, "snapshot", None)
    rows = snapshot() if callable(snapshot) else []
    return {
        "backend": getattr(ctx.sheets, "backend_name", "unknown"),
        "simulated": getattr(ctx.sheets, "backend_name", "") == "memory",
        "rows": rows,
    }


@router.get("/api/demo/sample-webhook")
def sample_webhook(
    call_id: str,
    session: Session = Depends(get_session),
    ctx: AppContext = Depends(get_ctx),
    _: None = Depends(require_api_key),
):
    call = store.get_call(session, call_id)
    if call is None or not call.is_simulated:
        raise NotFoundError("Simulated call not found.")
    campaign = store.get_campaign(session, call.campaign_id)
    technician = store.get_technician(session, call.technician_id)
    if campaign is None or technician is None:
        raise NotFoundError("Simulated call not found.")
    message = build_demo_message(
        scenario=technician.demo_scenario or "ambiguous",
        internal_call_id=call.id,
        provider_call_id=call.provider_call_id or f"demo-{call.id}",
        technician_name=technician.name,
        phone_number=technician.phone_number,
        proposed_date=campaign.proposed_date,
        now=ctx.clock.now(),
    )
    return {"message": message}


def _latest_result_id(session: Session, technician_id: str) -> str | None:
    for call in store.recent_calls(session, limit=200):
        if call.technician_id != technician_id:
            continue
        result = store.result_for_call(session, call.id)
        if result is not None:
            return result.id
    return None


def _campaign(session: Session, campaign_id: str) -> CampaignOut:
    campaign = store.get_campaign(session, campaign_id)
    if campaign is None:
        raise NotFoundError("Campaign not found.")
    calls = store.calls_for_campaign(session, campaign.id)
    return campaign_out(campaign, store.campaign_targets(session, campaign.id), campaign_counts(calls))


def _require_read(request: Request, ctx: AppContext) -> None:
    if ctx.settings.dashboard_public_reads:
        return
    provided = request.headers.get("x-api-key", "")
    if secrets_equal(provided, ctx.settings.api_key):
        return
    raise UnauthorizedError("API key is missing or invalid.")


def _mode(ctx: AppContext) -> dict:
    settings = ctx.settings
    return {
        "demo_mode": settings.demo_mode,
        "real_calls_armed": settings.allow_real_calls and not settings.demo_mode and settings.vapi_configured,
        "sheets": getattr(ctx.sheets, "backend_name", "unknown"),
        "display_timezone": settings.display_timezone,
        "label": (
            "Demonstration data"
            if settings.demo_mode or getattr(ctx.sheets, "backend_name", "") == "memory"
            else "Live configuration"
        ),
    }
