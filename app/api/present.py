"""Serialize stored rows for the API. Phone numbers are masked."""

from __future__ import annotations

from app.core.phones import mask_phone
from app.models.entities import AvailabilityResultRow, CallAttempt, Campaign, Technician
from app.schemas.api import CallOut, CampaignOut, ResultOut, TechnicianOut
from app.schemas.enums import AvailabilityStatus, CallStatus, CampaignStatus, JobAcceptance, Outcome


def technician_out(
    technician: Technician,
    *,
    include_email: bool,
    latest_result_id: str | None = None,
) -> TechnicianOut:
    return TechnicianOut(
        technician_id=technician.technician_id,
        name=technician.name,
        phone_masked=mask_phone(technician.phone_number),
        email=technician.email if include_email else None,
        preferred_language=technician.preferred_language,
        availability_status=technician.availability_status,
        available_date=technician.available_date,
        available_time_window=technician.available_time_window,
        job_acceptance=technician.job_acceptance,
        call_status=technician.call_status,
        call_attempt_count=technician.call_attempt_count,
        last_call_at=technician.last_call_at,
        next_follow_up_at=technician.next_follow_up_at,
        call_summary=technician.call_summary,
        manual_review_required=technician.manual_review_required,
        last_error=technician.last_error,
        sheets_sync_status=technician.sheets_sync_status,
        is_synthetic=technician.is_synthetic,
        updated_at=technician.updated_at,
        latest_result_id=latest_result_id,
    )


def result_out(result: AvailabilityResultRow, *, include_evidence: bool) -> ResultOut:
    return ResultOut(
        id=result.id,
        call_id=result.call_id,
        technician_id=result.technician_id,
        outcome=Outcome(result.outcome),
        availability_status=AvailabilityStatus(result.availability_status),
        available_date=result.available_date,
        available_time_window=result.available_time_window,
        job_acceptance=JobAcceptance(result.job_acceptance),
        callback_requested=result.callback_requested,
        callback_time=result.callback_time,
        summary=result.summary,
        evidence_excerpt=result.evidence_excerpt if include_evidence else None,
        manual_review_required=result.manual_review_required,
        review_reason=result.review_reason,
        review_status=result.review_status,
        sheets_sync_status=result.sheets_sync_status,
        sheets_sync_error=result.sheets_sync_error,
        is_simulated=result.is_simulated,
        updated_at=result.updated_at,
    )


def call_out(
    call: CallAttempt,
    *,
    technician_name: str | None,
    result: AvailabilityResultRow | None,
    include_evidence: bool,
) -> CallOut:
    return CallOut(
        id=call.id,
        campaign_id=call.campaign_id,
        technician_id=call.technician_id,
        technician_name=technician_name,
        provider=call.provider,
        provider_call_id=call.provider_call_id,
        status=CallStatus(call.status),
        attempt_number=call.attempt_number,
        is_simulated=call.is_simulated,
        ended_reason=call.ended_reason,
        duration_seconds=call.duration_seconds,
        error=call.error,
        started_at=call.started_at,
        ended_at=call.ended_at,
        created_at=call.created_at,
        result=result_out(result, include_evidence=include_evidence) if result else None,
    )


def campaign_out(campaign: Campaign, technician_ids: list[str], counts: dict[str, int]) -> CampaignOut:
    return CampaignOut(
        id=campaign.id,
        name=campaign.name,
        status=CampaignStatus(campaign.status),
        simulated=campaign.simulated,
        company_name=campaign.company_name,
        job_description=campaign.job_description,
        proposed_date=campaign.proposed_date,
        proposed_time_window=campaign.proposed_time_window,
        max_attempts=campaign.max_attempts,
        cooldown_seconds=campaign.cooldown_seconds,
        concurrency_limit=campaign.concurrency_limit,
        technician_ids=technician_ids,
        created_at=campaign.created_at,
        started_at=campaign.started_at,
        completed_at=campaign.completed_at,
        last_error=campaign.last_error,
        counts=counts,
    )


def campaign_counts(calls: list[CallAttempt]) -> dict[str, int]:
    return {
        "total": len(calls),
        "pending": sum(1 for call in calls if call.status == "pending"),
        "in_flight": sum(
            1 for call in calls if call.status in {"dispatching", "queued", "ringing", "in_progress", "awaiting_report"}
        ),
        "completed": sum(1 for call in calls if call.status == "completed"),
        "unanswered": sum(1 for call in calls if call.status == "unanswered"),
        "failed": sum(1 for call in calls if call.status == "failed"),
    }
