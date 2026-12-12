"""Campaign orchestration.

Call rows and extracted results are committed before any Google Sheets write.
A spreadsheet outage leaves a failed sync status that can be retried without
placing another call. Webhook event keys are unique, so a duplicate provider
event does not create a second result.
"""

from __future__ import annotations

from datetime import date, timedelta

from sqlalchemy import update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.clock import as_utc, format_in_zone
from app.core.context import AppContext
from app.core.errors import (
    ConflictError,
    ForbiddenError,
    NotFoundError,
    ProviderError,
    SheetsError,
    ValidationFailure,
)
from app.core.logging import call_id_var, campaign_id_var, get_logger, request_id_var
from app.core.phones import PhoneNumberError, normalize_phone
from app.models.entities import (
    AvailabilityResultRow,
    CallAttempt,
    Campaign,
    CampaignTarget,
    Technician,
)
from app.repositories import store
from app.schemas.api import CampaignCreate, ReviewRequest
from app.schemas.enums import (
    NO_CONVERSATION_OUTCOMES,
    RETRYABLE_CALL_STATUSES,
    TERMINAL_CALL_STATUSES,
    AvailabilityStatus,
    CallStatus,
    CampaignStatus,
    JobAcceptance,
    Outcome,
    ReviewStatus,
    SyncStatus,
)
from app.services.demo.catalog import DEMO_TECHNICIANS, build_demo_message
from app.services.extraction.dates import local_today, next_weekday, normalize_window
from app.services.extraction.extractor import (
    ExtractedAvailability,
    ExtractionInput,
    extract_availability,
)
from app.services.outreach.states import (
    can_transition,
    classify_ended_reason,
    provider_status_to_call_status,
    retry_delay_seconds,
    terminal_status_for_outcome,
)
from app.services.voice.base import OutboundCallRequest
from app.services.voice.demo import DemoVoiceProvider
from app.services.voice.events import (
    call_cost,
    call_window,
    ended_reason,
    event_key,
    external_call_id,
    provider_call_id,
    structured_data,
    unwrap_message,
    user_speech,
)

logger = get_logger(__name__)
_TERMINAL_VALUES = {status.value for status in TERMINAL_CALL_STATUSES}
_IN_FLIGHT = {
    CallStatus.DISPATCHING.value,
    CallStatus.QUEUED.value,
    CallStatus.RINGING.value,
    CallStatus.IN_PROGRESS.value,
    CallStatus.AWAITING_REPORT.value,
}


class OutreachService:
    def __init__(self, ctx: AppContext) -> None:
        self.ctx = ctx

    def sync_contacts(self, session: Session) -> dict:
        records = self.ctx.sheets.read_technicians()
        imported = 0
        skipped: list[str] = []
        for record in records:
            technician_id = (record.get("technician_id") or "").strip()
            name = (record.get("name") or "").strip()
            if not technician_id or not name:
                skipped.append(technician_id or "(blank id)")
                continue
            try:
                phone = normalize_phone(record.get("phone_number") or "")
            except PhoneNumberError:
                skipped.append(technician_id)
                continue
            self._upsert_contact(session, technician_id, name, phone, record)
            imported += 1
        session.commit()
        return {"imported": imported, "skipped": skipped}

    def create_campaign(self, session: Session, body: CampaignCreate) -> Campaign:
        now = self.ctx.clock.now()
        technicians = self._selected_technicians(session, body.technician_ids)
        if not technicians:
            raise ValidationFailure(
                "No technicians are available for this campaign. "
                "In demo mode they are seeded on startup. Otherwise sync the spreadsheet."
            )
        limit = self.ctx.settings.max_technicians_per_campaign
        if len(technicians) > limit:
            raise ValidationFailure(f"A campaign can include at most {limit} technicians.")
        proposed = (
            body.proposed_date or next_weekday(local_today(now, self.ctx.settings.display_timezone), 1).isoformat()
        )
        self._parse_date(proposed, field_name="proposed_date")
        window = normalize_window(body.proposed_time_window or self.ctx.settings.proposed_time_window)
        if window is None:
            raise ValidationFailure("proposed_time_window must be a range such as 08:00-17:00 or afternoon.")
        simulated = True if self.ctx.settings.demo_mode else (True if body.simulate is None else body.simulate)
        campaign = Campaign(
            name=body.name.strip(),
            status=CampaignStatus.DRAFT.value,
            simulated=simulated,
            company_name=(body.company_name or self.ctx.settings.company_name).strip(),
            job_description=(body.job_description or self.ctx.settings.job_description).strip(),
            proposed_date=proposed,
            proposed_time_window=window,
            max_attempts=body.max_attempts or self.ctx.settings.max_call_attempts,
            cooldown_seconds=(
                self.ctx.settings.retry_cooldown_seconds if body.cooldown_seconds is None else body.cooldown_seconds
            ),
            concurrency_limit=body.concurrency_limit or self.ctx.settings.campaign_concurrency,
            created_at=now,
        )
        session.add(campaign)
        session.flush()
        for technician in technicians:
            session.add(CampaignTarget(campaign_id=campaign.id, technician_id=technician.technician_id))
        store.add_audit(
            session,
            action="campaign.created",
            detail=f"simulated={simulated} technicians={len(technicians)}",
            now=now,
            correlation_id=request_id_var.get(),
            campaign_id=campaign.id,
        )
        session.commit()
        return campaign

    def start_campaign(self, session: Session, campaign_id: str, *, confirm_real_calls: bool) -> dict:
        campaign = self._require_campaign(session, campaign_id)
        campaign_id_var.set(campaign.id)
        if campaign.status != CampaignStatus.DRAFT.value:
            raise ConflictError("Only a draft campaign can be started.")
        now = self.ctx.clock.now()
        locked = session.execute(
            update(Campaign)
            .where(Campaign.id == campaign.id, Campaign.status == CampaignStatus.DRAFT.value)
            .values(status=CampaignStatus.RUNNING.value, started_at=now)
        )
        rowcount = int(getattr(locked, "rowcount", 0) or 0)
        if rowcount != 1:
            session.rollback()
            raise ConflictError("Only a draft campaign can be started.")
        session.refresh(campaign)
        if not campaign.simulated:
            blockers = self.ctx.settings.real_call_blockers(confirm=confirm_real_calls)
            if blockers:
                session.rollback()
                raise ForbiddenError(" ".join(blockers), details={"blockers": blockers})
        targets = store.campaign_targets(session, campaign.id)
        for technician_id in targets:
            technician = store.get_technician(session, technician_id)
            if technician is None:
                continue
            session.add(
                CallAttempt(
                    campaign_id=campaign.id,
                    technician_id=technician.technician_id,
                    provider="demo" if campaign.simulated else "vapi",
                    status=CallStatus.PENDING.value,
                    attempt_number=technician.call_attempt_count + 1,
                    is_simulated=campaign.simulated,
                    created_at=now,
                )
            )
        session.commit()
        self.dispatch_ready(session)
        session.refresh(campaign)
        calls = store.calls_for_campaign(session, campaign.id)
        return {
            "campaign_id": campaign.id,
            "status": campaign.status,
            "simulated": campaign.simulated,
            "dispatched": sum(1 for call in calls if call.status != CallStatus.PENDING.value),
            "failed": sum(1 for call in calls if call.status == CallStatus.FAILED.value),
            "pending": sum(1 for call in calls if call.status == CallStatus.PENDING.value),
        }

    def retry_call(self, session: Session, call_id: str) -> CallAttempt:
        call = self._require_call(session, call_id)
        campaign = self._require_campaign(session, call.campaign_id)
        technician = self._require_technician(session, call.technician_id)
        if call.status not in {status.value for status in RETRYABLE_CALL_STATUSES}:
            raise ConflictError("Only an unanswered, busy, voicemail, or failed call can be retried.")
        if store.active_call_for_phone(session, technician.phone_number) is not None:
            raise ConflictError("A call is already in progress for this phone number.")
        if call.attempt_number >= campaign.max_attempts:
            raise ConflictError(f"This technician has reached the attempt limit of {campaign.max_attempts}.")
        delay = retry_delay_seconds(
            call.attempt_number,
            campaign.cooldown_seconds,
            self.ctx.settings.retry_cooldown_cap_seconds,
        )
        anchor = as_utc(call.ended_at) or as_utc(call.created_at) or self.ctx.clock.now()
        earliest = anchor + timedelta(seconds=delay)
        now = self.ctx.clock.now()
        if now < earliest:
            when = format_in_zone(earliest, self.ctx.settings.display_timezone)
            raise ConflictError(f"Retry is available after {when}.", details={"retry_after": earliest.isoformat()})
        if not campaign.simulated:
            blockers = self.ctx.settings.real_call_blockers(confirm=True)
            if blockers:
                raise ForbiddenError(" ".join(blockers), details={"blockers": blockers})
        replacement = CallAttempt(
            campaign_id=campaign.id,
            technician_id=technician.technician_id,
            provider=call.provider,
            status=CallStatus.PENDING.value,
            attempt_number=call.attempt_number + 1,
            is_simulated=campaign.simulated,
            created_at=now,
        )
        session.add(replacement)
        if campaign.status == CampaignStatus.COMPLETED.value:
            campaign.status = CampaignStatus.RUNNING.value
            campaign.completed_at = None
        session.commit()
        self.dispatch_ready(session)
        session.refresh(replacement)
        return replacement

    def dispatch_ready(self, session: Session) -> None:
        campaigns = [
            campaign for campaign in store.list_campaigns(session) if campaign.status == CampaignStatus.RUNNING.value
        ]
        for campaign in campaigns:
            self._dispatch_campaign(session, campaign)
            self._refresh_campaign(session, campaign.id)

    def handle_webhook(self, session: Session, payload: dict, *, dispatch_next: bool = True) -> dict:
        message = unwrap_message(payload)
        kind = str(message.get("type") or "unknown")
        call = self._find_call(session, message)
        if call is None:
            logger.info("webhook ignored type=%s reason=unknown_call", kind)
            return {"ignored": True, "duplicate": False, "type": kind}
        campaign_id_var.set(call.campaign_id)
        call_id_var.set(call.id)
        key = event_key(message)
        session.add(store_event(key, provider_call_id(message), kind, self.ctx.clock.now()))
        try:
            session.flush()
        except IntegrityError:
            session.rollback()
            logger.info("webhook duplicate key=%s", key)
            return {"ignored": False, "duplicate": True, "type": kind, "call_id": call.id}
        if kind == "status-update":
            self._apply_status(session, call, message)
        elif kind == "end-of-call-report":
            self._apply_report(session, call, message)
        else:
            store.add_audit(
                session,
                action="webhook.ignored",
                detail=kind,
                now=self.ctx.clock.now(),
                correlation_id=request_id_var.get(),
                campaign_id=call.campaign_id,
                call_id=call.id,
            )
        session.commit()
        result = store.result_for_call(session, call.id)
        if result is not None and result.sheets_sync_status == SyncStatus.PENDING.value:
            self.sync_result(session, result.id)
        if dispatch_next:
            self.dispatch_ready(session)
        return {
            "ignored": False,
            "duplicate": False,
            "type": kind,
            "call_id": call.id,
            "result_id": result.id if result is not None else None,
        }

    def review_result(self, session: Session, result_id: str, body: ReviewRequest) -> AvailabilityResultRow:
        result = store.get_result(session, result_id)
        if result is None:
            raise NotFoundError("Result not found.")
        technician = self._require_technician(session, result.technician_id)
        call = self._require_call(session, result.call_id)
        now = self.ctx.clock.now()
        if body.decision == "approve":
            result.review_status = ReviewStatus.APPROVED.value
            result.manual_review_required = False
            result.review_note = body.note
        else:
            self._apply_correction(result, body)
            result.review_status = ReviewStatus.CORRECTED.value
            result.manual_review_required = False
            result.review_note = body.note
        result.reviewed_at = now
        result.updated_at = now
        result.outcome = _outcome_for_status(result.availability_status).value
        result.sheets_sync_status = SyncStatus.PENDING.value
        self._copy_result_onto_technician(technician, result, call, now)
        store.add_audit(
            session,
            action="result.reviewed",
            detail=body.decision,
            now=now,
            correlation_id=request_id_var.get(),
            campaign_id=result.campaign_id,
            call_id=result.call_id,
        )
        session.commit()
        self.sync_result(session, result.id)
        session.refresh(result)
        return result

    def sync_result(self, session: Session, result_id: str) -> None:
        result = store.get_result(session, result_id)
        if result is None:
            return
        technician = store.get_technician(session, result.technician_id)
        if technician is None:
            return
        fields = sheet_fields(technician, self.ctx.settings.display_timezone)
        try:
            self.ctx.sheets.upsert_result(technician.technician_id, fields)
        except SheetsError as exc:
            result.sheets_sync_status = SyncStatus.FAILED.value
            result.sheets_sync_attempts += 1
            result.sheets_sync_error = exc.message[:500]
            result.sheets_synced_at = None
            technician.sheets_sync_status = SyncStatus.FAILED.value
            technician.last_error = exc.message[:500]
            logger.warning(
                "sheets sync failed technician_id=%s result_id=%s",
                technician.technician_id,
                result.id,
            )
        else:
            result.sheets_sync_status = SyncStatus.SYNCED.value
            result.sheets_sync_error = None
            result.sheets_synced_at = self.ctx.clock.now()
            technician.sheets_sync_status = SyncStatus.SYNCED.value
            current_error = technician.last_error or ""
            if "spreadsheet" in current_error.lower() or "google sheets" in current_error.lower():
                technician.last_error = None
        result.updated_at = self.ctx.clock.now()
        technician.updated_at = self.ctx.clock.now()
        session.commit()

    def sync_pending(self, session: Session) -> dict:
        pending = store.unsynced_results(session)
        synced = 0
        failed = 0
        for result in pending:
            self.sync_result(session, result.id)
            session.refresh(result)
            if result.sheets_sync_status == SyncStatus.SYNCED.value:
                synced += 1
            else:
                failed += 1
        return {"synced": synced, "failed": failed}

    def replay_demo(self, session: Session, call_id: str) -> dict:
        if not self._demo_replay_allowed():
            raise ForbiddenError("Demo replay is available only while demo mode is on or the call is simulated.")
        call = self._require_call(session, call_id)
        if not call.is_simulated:
            raise ForbiddenError("Demo replay cannot target a real call.")
        campaign = self._require_campaign(session, call.campaign_id)
        technician = self._require_technician(session, call.technician_id)
        message = build_demo_message(
            scenario=technician.demo_scenario or "ambiguous",
            internal_call_id=call.id,
            provider_call_id=call.provider_call_id or f"demo-{call.id}",
            technician_name=technician.name,
            phone_number=technician.phone_number,
            proposed_date=campaign.proposed_date,
            now=self.ctx.clock.now(),
        )
        if call.provider_call_id is None:
            call.provider_call_id = message["call"]["id"]
            session.commit()
        return self.handle_webhook(session, {"message": message})

    def _demo_replay_allowed(self) -> bool:
        return True

    def _dispatch_campaign(self, session: Session, campaign: Campaign) -> None:
        guard = 0
        while guard < 50:
            guard += 1
            placed = self._fill_slots(session, campaign)
            if placed == 0:
                break
            if not (campaign.simulated and self.ctx.settings.demo_auto_complete):
                break

    def _fill_slots(self, session: Session, campaign: Campaign) -> int:
        calls = store.calls_for_campaign(session, campaign.id)
        in_flight = sum(1 for call in calls if call.status in _IN_FLIGHT)
        slots = max(0, campaign.concurrency_limit - in_flight)
        if slots == 0:
            return 0
        placed = 0
        for call in store.pending_calls(session, campaign.id):
            if slots <= 0:
                break
            outcome = self._place(session, campaign, call.id)
            if outcome == "skipped":
                continue
            placed += 1
            if outcome == "in_flight" or (campaign.simulated and outcome == "finished"):
                slots -= 1
        return placed

    def _place(self, session: Session, campaign: Campaign, call_id: str) -> str:
        call = self._require_call(session, call_id)
        technician = self._require_technician(session, call.technician_id)
        if store.active_call_for_phone(session, technician.phone_number) is not None:
            return "skipped"
        call.status = CallStatus.DISPATCHING.value
        call.active_phone_key = technician.phone_number
        try:
            session.flush()
        except IntegrityError:
            session.rollback()
            return "skipped"
        now = self.ctx.clock.now()
        if not campaign.simulated and technician.phone_number not in self._authorized():
            self._fail_placed_call(
                session,
                call,
                technician,
                "This number is not in AUTHORIZED_TEST_NUMBERS, so it was not dialed.",
                now,
            )
            return "finished"
        request = OutboundCallRequest(
            internal_call_id=call.id,
            campaign_id=campaign.id,
            technician_id=technician.technician_id,
            technician_name=technician.name,
            phone_number=technician.phone_number,
            company_name=campaign.company_name,
            job_description=campaign.job_description,
            proposed_date=campaign.proposed_date,
            proposed_time_window=campaign.proposed_time_window,
            preferred_language=technician.preferred_language or self.ctx.settings.preferred_language_default,
        )
        try:
            provider = DemoVoiceProvider() if campaign.simulated else self.ctx.voice
            if not campaign.simulated and getattr(provider, "simulated", False):
                raise ForbiddenError("Refusing to place a real call through the demo provider.")
            result = provider.create_outbound_call(request)
        except Exception as exc:
            session.rollback()
            call = self._require_call(session, call_id)
            technician = self._require_technician(session, call.technician_id)
            message = exc.message if isinstance(exc, ProviderError) else "The voice provider request failed."
            if isinstance(exc, ForbiddenError):
                message = exc.message
            self._fail_placed_call(session, call, technician, message, self.ctx.clock.now())
            return "finished"
        call.provider_call_id = result.provider_call_id
        call.provider = "demo" if result.simulated else "vapi"
        call.is_simulated = result.simulated
        mapped = provider_status_to_call_status(result.status)
        if can_transition(call.status, mapped.value):
            call.status = mapped.value
        if call.started_at is None and call.status == CallStatus.IN_PROGRESS.value:
            call.started_at = now
        technician.call_attempt_count = call.attempt_number
        technician.call_status = call.status
        technician.last_call_at = now
        technician.updated_at = now
        technician.last_error = None
        session.commit()
        if campaign.simulated and self.ctx.settings.demo_auto_complete:
            self._complete_simulation(session, campaign, call.id, technician)
            return "finished"
        return "in_flight"

    def _complete_simulation(self, session: Session, campaign: Campaign, call_id: str, technician: Technician) -> None:
        call = self._require_call(session, call_id)
        message = build_demo_message(
            scenario=technician.demo_scenario or "ambiguous",
            internal_call_id=call.id,
            provider_call_id=call.provider_call_id or f"demo-{call.id}",
            technician_name=technician.name,
            phone_number=technician.phone_number,
            proposed_date=campaign.proposed_date,
            now=self.ctx.clock.now(),
        )
        self.handle_webhook(session, {"message": message}, dispatch_next=False)

    def _apply_status(self, session: Session, call: CallAttempt, message: dict) -> None:
        raw = str(message.get("status") or "")
        reason = ended_reason(message)
        now = self.ctx.clock.now()
        if raw == "ended":
            conversation = classify_ended_reason(reason)
            if conversation is not None:
                self._finalize_no_conversation(session, call, conversation, reason, message, now)
                return
            if can_transition(call.status, CallStatus.AWAITING_REPORT.value):
                call.status = CallStatus.AWAITING_REPORT.value
                call.ended_reason = reason
            self._touch_technician_status(session, call, now)
            return
        mapped = provider_status_to_call_status(raw)
        if can_transition(call.status, mapped.value):
            call.status = mapped.value
            if call.started_at is None and mapped == CallStatus.IN_PROGRESS:
                call.started_at = now
        self._touch_technician_status(session, call, now)

    def _apply_report(self, session: Session, call: CallAttempt, message: dict) -> None:
        now = self.ctx.clock.now()
        reason = ended_reason(message)
        speech = user_speech(message)
        no_conversation = classify_ended_reason(reason)
        existing = store.result_for_call(session, call.id)
        if (
            call.status in _TERMINAL_VALUES
            and existing is not None
            and not (existing.outcome in {item.value for item in NO_CONVERSATION_OUTCOMES} and speech)
        ):
            return
        if no_conversation is not None and not speech:
            self._finalize_no_conversation(session, call, no_conversation, reason, message, now)
            return
        campaign = self._require_campaign(session, call.campaign_id)
        extracted = extract_availability(
            ExtractionInput(
                technician_id=call.technician_id,
                call_id=call.id,
                proposed_date=self._parse_date(campaign.proposed_date, field_name="proposed_date"),
                proposed_time_window=campaign.proposed_time_window,
                provider_structured=structured_data(message),
                transcript_user_text=speech,
                ended_reason=reason,
                now=now,
                timezone_name=self.ctx.settings.display_timezone,
            )
        )
        self._write_extraction(session, call, extracted, reason, message, now, CallStatus.COMPLETED)

    def _finalize_no_conversation(
        self,
        session: Session,
        call: CallAttempt,
        outcome: Outcome,
        reason: str | None,
        message: dict,
        now,
    ) -> None:
        existing = store.result_for_call(session, call.id)
        if existing is not None and call.status in _TERMINAL_VALUES:
            return
        extracted = extract_availability(
            ExtractionInput(
                technician_id=call.technician_id,
                call_id=call.id,
                proposed_date=None,
                proposed_time_window=None,
                provider_structured=None,
                transcript_user_text="",
                ended_reason=reason,
                now=now,
                timezone_name=self.ctx.settings.display_timezone,
                no_conversation=outcome,
            )
        )
        self._write_extraction(
            session,
            call,
            extracted,
            reason,
            message,
            now,
            terminal_status_for_outcome(outcome),
        )

    def _write_extraction(
        self,
        session: Session,
        call: CallAttempt,
        extracted: ExtractedAvailability,
        reason: str | None,
        message: dict,
        now,
        status: CallStatus,
    ) -> None:
        refining = call.status in _TERMINAL_VALUES and status == CallStatus.COMPLETED
        if can_transition(call.status, status.value) or refining:
            call.status = status.value
        call.ended_reason = reason
        call.active_phone_key = None
        started, ended = call_window(message)
        if started is not None:
            call.started_at = started
        call.ended_at = ended or now
        if call.started_at and call.ended_at and call.ended_at >= call.started_at:
            call.duration_seconds = int((call.ended_at - call.started_at).total_seconds())
        cost = call_cost(message)
        if cost is not None:
            call.provider_cost = cost
        if status == CallStatus.FAILED and reason:
            call.error = reason
        technician = self._require_technician(session, call.technician_id)
        result = self._save_result(session, call, extracted, now)
        self._copy_result_onto_technician(technician, result, call, now)
        if call.error:
            technician.last_error = call.error
        store.add_audit(
            session,
            action="call.completed",
            detail=f"outcome={extracted.outcome.value} simulated={call.is_simulated}",
            now=now,
            correlation_id=request_id_var.get(),
            campaign_id=call.campaign_id,
            call_id=call.id,
        )

    def _save_result(
        self, session: Session, call: CallAttempt, extracted: ExtractedAvailability, now
    ) -> AvailabilityResultRow:
        result = store.result_for_call(session, call.id)
        if result is None:
            result = AvailabilityResultRow(
                call_id=call.id,
                campaign_id=call.campaign_id,
                technician_id=call.technician_id,
                created_at=now,
                outcome=extracted.outcome.value,
                availability_status=extracted.availability_status.value,
                job_acceptance=extracted.job_acceptance.value,
                summary="",
                is_simulated=call.is_simulated,
            )
            session.add(result)
        result.outcome = extracted.outcome.value
        result.availability_status = extracted.availability_status.value
        result.available_date = extracted.available_date
        result.available_time_window = extracted.available_time_window
        result.job_acceptance = extracted.job_acceptance.value
        result.callback_requested = extracted.callback_requested
        result.callback_time = extracted.callback_time
        result.summary = extracted.summary
        limit = self.ctx.settings.transcript_excerpt_max_chars
        if self.ctx.settings.transcript_retention_hours <= 0:
            result.evidence_excerpt = None
        else:
            text = extracted.evidence_excerpt or ""
            result.evidence_excerpt = text[:limit] or None
        result.manual_review_required = extracted.manual_review_required
        result.review_reason = extracted.review_reason
        result.review_status = (
            ReviewStatus.PENDING.value if extracted.manual_review_required else ReviewStatus.NOT_REQUIRED.value
        )
        result.sheets_sync_status = SyncStatus.PENDING.value
        result.is_simulated = call.is_simulated
        result.updated_at = now
        return result

    def _copy_result_onto_technician(
        self, technician: Technician, result: AvailabilityResultRow, call: CallAttempt, now
    ) -> None:
        technician.availability_status = result.availability_status
        technician.available_date = result.available_date
        technician.available_time_window = result.available_time_window
        technician.job_acceptance = result.job_acceptance
        technician.call_status = call.status
        technician.call_summary = result.summary
        technician.manual_review_required = result.manual_review_required
        technician.last_call_at = call.ended_at or now
        technician.updated_at = now
        technician.sheets_sync_status = SyncStatus.PENDING.value
        if result.callback_requested and result.callback_time is not None:
            technician.next_follow_up_at = result.callback_time
        elif call.status in {item.value for item in RETRYABLE_CALL_STATUSES}:
            delay = retry_delay_seconds(
                call.attempt_number,
                self.ctx.settings.retry_cooldown_seconds,
                self.ctx.settings.retry_cooldown_cap_seconds,
            )
            technician.next_follow_up_at = now + timedelta(seconds=delay)
        else:
            technician.next_follow_up_at = None

    def _fail_placed_call(self, session: Session, call: CallAttempt, technician: Technician, message: str, now) -> None:
        call.status = CallStatus.FAILED.value
        call.error = message
        call.active_phone_key = None
        call.ended_at = now
        call.is_simulated = call.is_simulated or False
        technician.call_attempt_count = call.attempt_number
        technician.call_status = call.status
        technician.last_error = message
        technician.last_call_at = now
        technician.updated_at = now
        extracted = extract_availability(
            ExtractionInput(
                technician_id=technician.technician_id,
                call_id=call.id,
                proposed_date=None,
                proposed_time_window=None,
                provider_structured=None,
                transcript_user_text="",
                ended_reason="provider-error",
                now=now,
                timezone_name=self.ctx.settings.display_timezone,
                no_conversation=Outcome.FAILED,
            )
        )
        result = self._save_result(session, call, extracted, now)
        self._copy_result_onto_technician(technician, result, call, now)
        technician.last_error = message
        session.commit()
        self.sync_result(session, result.id)

    def _touch_technician_status(self, session: Session, call: CallAttempt, now) -> None:
        technician = store.get_technician(session, call.technician_id)
        if technician is None:
            return
        technician.call_status = call.status
        technician.updated_at = now

    def _find_call(self, session: Session, message: dict) -> CallAttempt | None:
        provider_id = provider_call_id(message)
        if provider_id:
            found = store.call_by_provider_id(session, provider_id)
            if found is not None:
                return found
        external = external_call_id(message)
        if external:
            found = store.get_call(session, external)
            if found is not None:
                if provider_id and not found.provider_call_id:
                    found.provider_call_id = provider_id
                return found
        return None

    def _refresh_campaign(self, session: Session, campaign_id: str) -> None:
        campaign = store.get_campaign(session, campaign_id)
        if campaign is None or campaign.status != CampaignStatus.RUNNING.value:
            return
        open_calls = [
            call for call in store.calls_for_campaign(session, campaign.id) if call.status not in _TERMINAL_VALUES
        ]
        if not open_calls:
            campaign.status = CampaignStatus.COMPLETED.value
            campaign.completed_at = self.ctx.clock.now()
            session.commit()

    def _apply_correction(self, result: AvailabilityResultRow, body: ReviewRequest) -> None:
        status = body.availability_status or AvailabilityStatus(result.availability_status)
        chosen_date = body.available_date if body.available_date is not None else result.available_date
        window = body.available_time_window if body.available_time_window is not None else result.available_time_window
        if status == AvailabilityStatus.CONFIRMED:
            if not chosen_date:
                raise ValidationFailure("Confirming availability requires available_date.")
            parsed = self._parse_date(chosen_date, field_name="available_date")
            today = local_today(self.ctx.clock.now(), self.ctx.settings.display_timezone)
            if parsed < today:
                raise ValidationFailure("Confirmed availability cannot use a past date.")
            result.available_date = parsed.isoformat()
            result.available_time_window = normalize_window(window) if window else None
            result.job_acceptance = (body.job_acceptance or JobAcceptance.ACCEPTED).value
        else:
            result.available_date = chosen_date or None
            result.available_time_window = normalize_window(window) if window else None
            if body.job_acceptance is not None:
                result.job_acceptance = body.job_acceptance.value
        result.availability_status = status.value
        if body.callback_requested is not None:
            result.callback_requested = body.callback_requested
        if body.callback_time is not None:
            result.callback_time = body.callback_time
            result.callback_requested = True
        result.summary = _summary_for_correction(result)

    def _selected_technicians(self, session: Session, technician_ids: list[str] | None) -> list[Technician]:
        if technician_ids:
            selected = []
            for technician_id in technician_ids:
                technician = store.get_technician(session, technician_id)
                if technician is None:
                    raise ValidationFailure(f"Unknown technician_id {technician_id}.")
                selected.append(technician)
            return selected
        return store.list_technicians(session)

    def _upsert_contact(self, session: Session, technician_id: str, name: str, phone: str, record: dict) -> None:
        now = self.ctx.clock.now()
        technician = store.get_technician(session, technician_id)
        if technician is None:
            technician = Technician(
                technician_id=technician_id,
                name=name,
                phone_number=phone,
                availability_status=AvailabilityStatus.UNKNOWN.value,
                job_acceptance=JobAcceptance.NOT_DISCUSSED.value,
                call_status=CallStatus.NOT_CALLED.value,
                call_attempt_count=0,
                manual_review_required=False,
                sheets_sync_status=SyncStatus.SYNCED.value,
                source="sheet",
                is_synthetic=False,
                created_at=now,
                updated_at=now,
            )
            session.add(technician)
        technician.name = name
        technician.phone_number = phone
        technician.email = (record.get("email") or "").strip() or None
        technician.preferred_language = (record.get("preferred_language") or "").strip() or None
        technician.updated_at = now
        if technician.call_attempt_count == 0:
            status = (record.get("availability_status") or "").strip()
            if status:
                technician.availability_status = status
            if record.get("call_status"):
                technician.call_status = record["call_status"].strip() or technician.call_status

    def _authorized(self) -> set[str]:
        try:
            return self.ctx.settings.authorized_numbers()
        except PhoneNumberError:
            return set()

    def _require_campaign(self, session: Session, campaign_id: str) -> Campaign:
        campaign = store.get_campaign(session, campaign_id)
        if campaign is None:
            raise NotFoundError("Campaign not found.")
        return campaign

    def _require_call(self, session: Session, call_id: str) -> CallAttempt:
        call = store.get_call(session, call_id)
        if call is None:
            raise NotFoundError("Call not found.")
        return call

    def _require_technician(self, session: Session, technician_id: str) -> Technician:
        technician = store.get_technician(session, technician_id)
        if technician is None:
            raise NotFoundError("Technician not found.")
        return technician

    def _parse_date(self, value: str, *, field_name: str) -> date:
        try:
            return date.fromisoformat(value)
        except ValueError as exc:
            raise ValidationFailure(f"{field_name} must be YYYY-MM-DD.") from exc


def sheet_fields(technician: Technician, zone_name: str) -> dict[str, str]:
    return {
        "availability_status": technician.availability_status,
        "available_date": technician.available_date or "",
        "available_time_window": technician.available_time_window or "",
        "job_acceptance": technician.job_acceptance,
        "call_status": technician.call_status,
        "call_attempt_count": str(technician.call_attempt_count),
        "last_call_at": format_in_zone(technician.last_call_at, zone_name) or "",
        "next_follow_up_at": format_in_zone(technician.next_follow_up_at, zone_name) or "",
        "call_summary": (technician.call_summary or "")[:500],
        "manual_review_required": "true" if technician.manual_review_required else "false",
        "last_error": technician.last_error or "",
        "updated_at": format_in_zone(technician.updated_at, zone_name) or "",
    }


def store_event(key: str, provider_id: str | None, kind: str, now):
    from app.models.entities import WebhookEvent

    return WebhookEvent(
        event_key=key[:200],
        provider_call_id=provider_id,
        event_type=kind[:64],
        received_at=now,
    )


def _outcome_for_status(status: str) -> Outcome:
    try:
        parsed = AvailabilityStatus(status)
    except ValueError:
        return Outcome.NEEDS_REVIEW
    return {
        AvailabilityStatus.CONFIRMED: Outcome.CONFIRMED_AVAILABLE,
        AvailabilityStatus.TENTATIVE: Outcome.TENTATIVE,
        AvailabilityStatus.UNAVAILABLE: Outcome.UNAVAILABLE,
        AvailabilityStatus.CALLBACK_REQUESTED: Outcome.CALLBACK_REQUESTED,
    }.get(parsed, Outcome.NEEDS_REVIEW)


def _summary_for_correction(result: AvailabilityResultRow) -> str:
    if result.availability_status == AvailabilityStatus.CONFIRMED.value:
        window = f" ({result.available_time_window})" if result.available_time_window else ""
        return f"Reviewed availability confirmed for {result.available_date}{window}."
    if result.availability_status == AvailabilityStatus.UNAVAILABLE.value:
        return "Reviewed result: technician is unavailable."
    if result.availability_status == AvailabilityStatus.CALLBACK_REQUESTED.value:
        return "Reviewed result: callback requested. Availability was not confirmed."
    if result.availability_status == AvailabilityStatus.TENTATIVE.value:
        return "Reviewed result: availability stays tentative."
    return "Reviewed result recorded without confirming availability."


def seed_demo_technicians(session: Session, ctx: AppContext) -> None:
    """Load fictional technicians when the database is empty and demo mode is on."""
    if store.list_technicians(session):
        _reload_memory_sheet(session, ctx)
        return
    if not ctx.settings.demo_mode:
        return
    now = ctx.clock.now()
    sheet_rows: list[dict[str, str]] = []
    for item in DEMO_TECHNICIANS:
        technician = Technician(
            technician_id=item["technician_id"],
            name=item["name"],
            phone_number=item["phone_number"],
            email=item["email"],
            preferred_language=item["preferred_language"],
            availability_status=AvailabilityStatus.UNKNOWN.value,
            job_acceptance=JobAcceptance.NOT_DISCUSSED.value,
            call_status=CallStatus.NOT_CALLED.value,
            call_attempt_count=0,
            manual_review_required=False,
            sheets_sync_status=SyncStatus.PENDING.value,
            source="synthetic",
            is_synthetic=True,
            demo_scenario=item["scenario"],
            created_at=now,
            updated_at=now,
        )
        session.add(technician)
        sheet_rows.append(
            {
                "technician_id": item["technician_id"],
                "name": item["name"],
                "phone_number": item["phone_number"],
                "email": item["email"],
                "preferred_language": item["preferred_language"],
                "availability_status": "unknown",
                "job_acceptance": "not_discussed",
                "call_status": "not_called",
                "call_attempt_count": "0",
                "manual_review_required": "false",
            }
        )
    session.commit()
    if getattr(ctx.sheets, "backend_name", "") == "memory":
        seed = getattr(ctx.sheets, "seed_contacts", None)
        if callable(seed):
            seed(sheet_rows)


def _reload_memory_sheet(session: Session, ctx: AppContext) -> None:
    if getattr(ctx.sheets, "backend_name", "") != "memory":
        return
    if ctx.sheets.snapshot():
        return
    rows = []
    for technician in store.list_technicians(session):
        payload = {
            "technician_id": technician.technician_id,
            "name": technician.name,
            "phone_number": technician.phone_number,
            "email": technician.email or "",
            "preferred_language": technician.preferred_language or "",
        }
        payload.update(sheet_fields(technician, ctx.settings.display_timezone))
        rows.append(payload)
    seed = getattr(ctx.sheets, "seed_contacts", None)
    if callable(seed):
        seed(rows)
