"""Persistence helpers. Business rules stay in the outreach service."""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.entities import (
    AuditLog,
    AvailabilityResultRow,
    CallAttempt,
    Campaign,
    CampaignTarget,
    Technician,
)
from app.schemas.enums import TERMINAL_CALL_STATUSES


def get_technician(session: Session, technician_id: str) -> Technician | None:
    return session.scalar(select(Technician).where(Technician.technician_id == technician_id))


def list_technicians(session: Session) -> list[Technician]:
    return list(session.scalars(select(Technician).order_by(Technician.name)))


def get_campaign(session: Session, campaign_id: str) -> Campaign | None:
    return session.get(Campaign, campaign_id)


def list_campaigns(session: Session) -> list[Campaign]:
    return list(session.scalars(select(Campaign).order_by(Campaign.created_at.desc())))


def campaign_targets(session: Session, campaign_id: str) -> list[str]:
    rows = session.scalars(select(CampaignTarget.technician_id).where(CampaignTarget.campaign_id == campaign_id))
    return list(rows)


def get_call(session: Session, call_id: str) -> CallAttempt | None:
    return session.get(CallAttempt, call_id)


def call_by_provider_id(session: Session, provider_call_id: str) -> CallAttempt | None:
    return session.scalar(select(CallAttempt).where(CallAttempt.provider_call_id == provider_call_id))


def result_for_call(session: Session, call_id: str) -> AvailabilityResultRow | None:
    return session.scalar(select(AvailabilityResultRow).where(AvailabilityResultRow.call_id == call_id))


def get_result(session: Session, result_id: str) -> AvailabilityResultRow | None:
    return session.get(AvailabilityResultRow, result_id)


def in_flight_count(session: Session, campaign_id: str) -> int:
    rows = session.scalars(select(CallAttempt).where(CallAttempt.campaign_id == campaign_id)).all()
    return sum(
        1
        for row in rows
        if row.status not in {status.value for status in TERMINAL_CALL_STATUSES} and row.status != "pending"
    )


def pending_calls(session: Session, campaign_id: str) -> list[CallAttempt]:
    rows = session.scalars(
        select(CallAttempt)
        .where(CallAttempt.campaign_id == campaign_id, CallAttempt.status == "pending")
        .order_by(CallAttempt.created_at)
    )
    return list(rows)


def calls_for_campaign(session: Session, campaign_id: str) -> list[CallAttempt]:
    return list(
        session.scalars(
            select(CallAttempt).where(CallAttempt.campaign_id == campaign_id).order_by(CallAttempt.created_at)
        )
    )


def recent_calls(session: Session, limit: int = 20) -> list[CallAttempt]:
    return list(session.scalars(select(CallAttempt).order_by(CallAttempt.created_at.desc()).limit(limit)))


def active_call_for_phone(session: Session, phone: str) -> CallAttempt | None:
    return session.scalar(select(CallAttempt).where(CallAttempt.active_phone_key == phone))


def unsynced_results(session: Session) -> list[AvailabilityResultRow]:
    return list(
        session.scalars(
            select(AvailabilityResultRow).where(AvailabilityResultRow.sheets_sync_status.in_(["pending", "failed"]))
        )
    )


def add_audit(
    session: Session,
    *,
    action: str,
    detail: str,
    now: datetime,
    correlation_id: str = "-",
    campaign_id: str | None = None,
    call_id: str | None = None,
) -> None:
    session.add(
        AuditLog(
            correlation_id=correlation_id,
            campaign_id=campaign_id,
            call_id=call_id,
            action=action,
            detail=detail[:1000],
            created_at=now,
        )
    )
