"""Structured availability extraction.

Provider JSON is untrusted. A result is confirmed only when the technician's
own words support a specific availability decision. A model-supplied status,
quote, or score cannot confirm availability on its own.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta

from pydantic import BaseModel

from app.schemas.enums import AvailabilityStatus, JobAcceptance, Outcome
from app.services.extraction.dates import (
    callback_moment,
    local_today,
    normalize_window,
    parse_spoken_date,
    parse_time_window,
)

_AFFIRMATIVE = (
    r"\byes\b",
    r"\byeah\b",
    r"\byep\b",
    r"\bsure\b",
    r"\bi can\b",
    r"\bi am available\b",
    r"\bi am free\b",
    r"\bthat works\b",
    r"\bworks for me\b",
    r"\bi will take\b",
    r"\bi can take\b",
    r"\bsounds good\b",
    r"\bi accept\b",
    r"\bcount me in\b",
)
_NEGATIVE = (
    r"\bno\b",
    r"\bnope\b",
    r"\bnah\b",
    r"\bcannot\b",
    r"\bcan not\b",
    r"\bunavailable\b",
    r"\bnot available\b",
    r"\bwill not be able\b",
    r"\bi decline\b",
    r"\bnot interested\b",
    r"\bi am booked\b",
    r"\bfully booked\b",
)
_TENTATIVE = (
    r"\bmaybe\b",
    r"\bnot sure\b",
    r"\bi think\b",
    r"\bpossibly\b",
    r"\bmight be\b",
    r"\bi guess\b",
    r"\blet me check\b",
    r"\bi will check\b",
)
_CALLBACK = (
    r"\bcall me\b",
    r"\bcallback\b",
    r"\bcall back\b",
    r"\bnot a good time\b",
    r"\bbad time\b",
    r"\bi am busy\b",
    r"\bon a job\b",
    r"\bin the middle of\b",
)


class ExtractedAvailability(BaseModel):
    technician_id: str
    call_id: str
    outcome: Outcome
    availability_status: AvailabilityStatus
    available_date: str | None = None
    available_time_window: str | None = None
    job_acceptance: JobAcceptance
    callback_requested: bool = False
    callback_time: datetime | None = None
    summary: str
    evidence_excerpt: str | None = None
    manual_review_required: bool = False
    review_reason: str | None = None


@dataclass
class ExtractionInput:
    technician_id: str
    call_id: str
    proposed_date: date | None
    proposed_time_window: str | None
    provider_structured: dict | str | None
    transcript_user_text: str
    ended_reason: str | None
    now: datetime
    timezone_name: str
    no_conversation: Outcome | None = None


@dataclass
class _Signals:
    affirmative: bool = False
    negative: bool = False
    tentative: bool = False
    callback: bool = False
    spoken_date: date | None = None
    date_in_past: bool = False
    window: str | None = None
    reasons: list[str] = field(default_factory=list)


@dataclass
class _Provider:
    status: AvailabilityStatus | None = None
    spoken_date: date | None = None
    window: str | None = None
    acceptance: JobAcceptance | None = None
    callback: bool | None = None
    notes: list[str] = field(default_factory=list)


def user_text_from_messages(messages: list | None, transcript: str | None) -> str:
    lines: list[str] = []
    for item in messages or []:
        if not isinstance(item, dict):
            continue
        role = str(item.get("role") or "").lower()
        if role not in {"user", "customer"}:
            continue
        content = item.get("message") or item.get("content") or ""
        if isinstance(content, str) and content.strip():
            lines.append(content.strip())
    if lines:
        return "\n".join(lines)
    if not transcript:
        return ""
    collected: list[str] = []
    for line in transcript.splitlines():
        stripped = line.strip()
        match = re.match(r"(?i)^(user|customer)\s*:\s*(.*)$", stripped)
        if match and match.group(2).strip():
            collected.append(match.group(2).strip())
    return "\n".join(collected)


def _normalize_speech(text: str) -> str:
    lowered = text.lower().replace("’", "'")
    replacements = {
        "can't": "cannot",
        "cant": "cannot",
        "won't": "will not",
        "i'm": "i am",
        "i’ll": "i will",
        "i'll": "i will",
    }
    for source, target in replacements.items():
        lowered = lowered.replace(source, target)
    return lowered


def _any(patterns: tuple[str, ...], text: str) -> bool:
    return any(re.search(pattern, text) for pattern in patterns)


def _signals(text: str, *, today: date, proposed: date | None) -> _Signals:
    speech = _normalize_speech(text)
    signals = _Signals(
        affirmative=_any(_AFFIRMATIVE, speech),
        negative=_any(_NEGATIVE, speech),
        tentative=_any(_TENTATIVE, speech),
        callback=_any(_CALLBACK, speech),
        window=parse_time_window(speech),
    )
    spoken, in_past = parse_spoken_date(speech, today=today, proposed=proposed)
    signals.spoken_date = spoken
    signals.date_in_past = in_past
    return signals


def _parse_provider(raw: dict | str | None) -> _Provider:
    provider = _Provider()
    if raw is None or raw == "":
        return provider
    payload: object = raw
    if isinstance(raw, str):
        try:
            payload = json.loads(raw)
        except json.JSONDecodeError:
            provider.notes.append("Provider structured output was not valid JSON.")
            return provider
    if not isinstance(payload, dict):
        provider.notes.append("Provider structured output was not an object.")
        return provider
    status = payload.get("availability_status")
    if isinstance(status, str):
        try:
            provider.status = AvailabilityStatus(status.strip().lower())
        except ValueError:
            provider.notes.append("Provider availability_status is not a supported value.")
    acceptance = payload.get("job_acceptance")
    if isinstance(acceptance, str):
        try:
            provider.acceptance = JobAcceptance(acceptance.strip().lower())
        except ValueError:
            provider.notes.append("Provider job_acceptance is not a supported value.")
    date_raw = payload.get("available_date")
    if isinstance(date_raw, str) and date_raw.strip():
        try:
            provider.spoken_date = date.fromisoformat(date_raw.strip()[:10])
        except ValueError:
            provider.notes.append("Provider available_date is not a valid date.")
    window = payload.get("available_time_window")
    if isinstance(window, str) and window.strip():
        normalized = normalize_window(window)
        if normalized:
            provider.window = normalized
        else:
            provider.notes.append("Provider time window could not be normalized.")
    callback = payload.get("callback_requested")
    if isinstance(callback, bool):
        provider.callback = callback
    return provider


def _summary(
    *,
    outcome: Outcome,
    status: AvailabilityStatus,
    day: date | None,
    window: str | None,
    acceptance: JobAcceptance,
) -> str:
    when = day.isoformat() if day else "an unspecified date"
    span = f" ({window})" if window else ""
    if outcome == Outcome.CONFIRMED_AVAILABLE:
        decision = "accepted the work" if acceptance == JobAcceptance.ACCEPTED else acceptance.value
        return f"Technician confirmed availability on {when}{span} and {decision}."
    if outcome == Outcome.UNAVAILABLE:
        return "Technician is unavailable and did not accept the work."
    if outcome == Outcome.CALLBACK_REQUESTED:
        return "Technician asked for a callback. Availability was not confirmed."
    if outcome == Outcome.TENTATIVE:
        return "Technician gave a tentative answer. Availability was not confirmed."
    if outcome == Outcome.UNANSWERED:
        return "Call was not answered."
    if outcome == Outcome.BUSY:
        return "The line was busy."
    if outcome == Outcome.VOICEMAIL:
        return "The call reached voicemail."
    if outcome == Outcome.FAILED:
        return "The call failed before a response was captured."
    if status == AvailabilityStatus.UNKNOWN:
        return "The response did not establish availability and needs review."
    return "The response needs review before availability can be recorded."


def extract_availability(data: ExtractionInput) -> ExtractedAvailability:
    excerpt = data.transcript_user_text.strip() or None
    if excerpt and len(excerpt) > 400:
        excerpt = excerpt[:400]

    if data.no_conversation is not None:
        outcome = data.no_conversation
        return ExtractedAvailability(
            technician_id=data.technician_id,
            call_id=data.call_id,
            outcome=outcome,
            availability_status=AvailabilityStatus.UNKNOWN,
            job_acceptance=JobAcceptance.NOT_DISCUSSED,
            summary=_summary(
                outcome=outcome,
                status=AvailabilityStatus.UNKNOWN,
                day=None,
                window=None,
                acceptance=JobAcceptance.NOT_DISCUSSED,
            ),
            evidence_excerpt=None,
            manual_review_required=False,
            review_reason=None,
        )

    today = local_today(data.now, data.timezone_name)
    signals = _signals(excerpt or "", today=today, proposed=data.proposed_date)
    provider = _parse_provider(data.provider_structured)
    reasons = list(signals.reasons) + list(provider.notes)

    has_speech = bool(excerpt)
    if not has_speech:
        reasons.append("Call ended without a technician response.")

    status = AvailabilityStatus.UNKNOWN
    acceptance = JobAcceptance.NOT_DISCUSSED
    chosen_date: date | None = None
    window = signals.window
    callback = False
    callback_at: datetime | None = None

    clean_yes = (
        has_speech and signals.affirmative and not signals.negative and not signals.tentative and not signals.callback
    )
    if signals.affirmative and signals.negative:
        reasons.append("Transcript contains both an acceptance and a refusal.")
    if signals.date_in_past:
        reasons.append("The date in the response is in the past.")

    if not has_speech:
        status = AvailabilityStatus.UNKNOWN
    elif signals.callback and not clean_yes:
        callback = True
        status = AvailabilityStatus.CALLBACK_REQUESTED
        acceptance = JobAcceptance.NOT_DISCUSSED
        callback_day = signals.spoken_date or (today + timedelta(days=1))
        callback_at = callback_moment(callback_day, signals.window, data.timezone_name)
        if signals.tentative or signals.affirmative:
            reasons.append("The callback request was mixed with an unclear availability answer.")
    elif signals.negative and not signals.affirmative:
        status = AvailabilityStatus.UNAVAILABLE
        acceptance = JobAcceptance.DECLINED
    elif signals.tentative or (signals.affirmative and signals.tentative):
        status = AvailabilityStatus.TENTATIVE
        acceptance = JobAcceptance.UNSURE
        reasons.append("Response was tentative and was not treated as confirmed availability.")
        chosen_date = None if signals.date_in_past else signals.spoken_date
    elif clean_yes:
        if signals.date_in_past:
            status = AvailabilityStatus.UNKNOWN
        else:
            chosen_date = signals.spoken_date or data.proposed_date
            if chosen_date is None:
                status = AvailabilityStatus.TENTATIVE
                acceptance = JobAcceptance.UNSURE
                reasons.append("Availability was affirmative but no date was established.")
            else:
                status = AvailabilityStatus.CONFIRMED
                acceptance = JobAcceptance.ACCEPTED
                if window is None:
                    window = normalize_window(data.proposed_time_window)
    else:
        reasons.append("Response did not clearly establish availability.")

    if (
        provider.spoken_date
        and chosen_date
        and provider.spoken_date != chosen_date
        and status == AvailabilityStatus.CONFIRMED
    ):
        reasons.append("Structured date does not match the date spoken in the transcript.")
        status = AvailabilityStatus.TENTATIVE
        acceptance = JobAcceptance.UNSURE

    if provider.status == AvailabilityStatus.CONFIRMED and status != AvailabilityStatus.CONFIRMED:
        reasons.append(
            "Provider structured output marked availability confirmed, "
            "but the transcript does not support confirmation."
        )
    if provider.status in {
        AvailabilityStatus.UNAVAILABLE,
        AvailabilityStatus.CALLBACK_REQUESTED,
    } and (status == AvailabilityStatus.CONFIRMED):
        reasons.append("Provider structured output disagrees with a confirming transcript.")
        status = AvailabilityStatus.UNKNOWN
        acceptance = JobAcceptance.UNSURE
        chosen_date = None

    if provider.callback and status == AvailabilityStatus.CONFIRMED:
        reasons.append("Provider structured output requested a callback.")
        status = AvailabilityStatus.CALLBACK_REQUESTED
        callback = True
        acceptance = JobAcceptance.UNSURE

    blocking = [reason for reason in reasons if _blocks_confirmation(reason)]
    review = bool(blocking) or status == AvailabilityStatus.UNKNOWN
    if status == AvailabilityStatus.CONFIRMED and blocking:
        status = AvailabilityStatus.TENTATIVE
        if acceptance == JobAcceptance.ACCEPTED:
            acceptance = JobAcceptance.UNSURE
        chosen_date = None
        reasons = blocking

    if status == AvailabilityStatus.CONFIRMED:
        outcome = Outcome.CONFIRMED_AVAILABLE
        review = False
        reasons = []
    elif status == AvailabilityStatus.UNAVAILABLE and not (signals.affirmative or signals.tentative):
        outcome = Outcome.UNAVAILABLE
        review = False
        reasons = [reason for reason in reasons if "Provider" in reason or "not valid" in reason]
        review = bool(reasons)
    elif status == AvailabilityStatus.CALLBACK_REQUESTED and not signals.affirmative:
        outcome = Outcome.CALLBACK_REQUESTED
        review = bool(reasons)
    elif status == AvailabilityStatus.TENTATIVE:
        outcome = Outcome.TENTATIVE
        review = True
    else:
        outcome = Outcome.NEEDS_REVIEW
        review = True

    if review and outcome == Outcome.CONFIRMED_AVAILABLE:
        outcome = Outcome.NEEDS_REVIEW
        status = AvailabilityStatus.UNKNOWN

    reason_text = " ".join(dict.fromkeys(reasons)) or None
    return ExtractedAvailability(
        technician_id=data.technician_id,
        call_id=data.call_id,
        outcome=outcome,
        availability_status=status,
        available_date=chosen_date.isoformat() if chosen_date and status == AvailabilityStatus.CONFIRMED else None,
        available_time_window=window if status == AvailabilityStatus.CONFIRMED else None,
        job_acceptance=acceptance,
        callback_requested=callback,
        callback_time=callback_at,
        summary=_summary(
            outcome=outcome,
            status=status,
            day=chosen_date if status == AvailabilityStatus.CONFIRMED else None,
            window=window if status == AvailabilityStatus.CONFIRMED else None,
            acceptance=acceptance,
        ),
        evidence_excerpt=excerpt,
        manual_review_required=review,
        review_reason=reason_text if review else None,
    )


def _blocks_confirmation(reason: str) -> bool:
    ignored = (
        "could not be normalized",
        "is not a supported value",
        "was not valid JSON",
        "was not an object",
    )
    return not any(fragment in reason for fragment in ignored)


def provider_payload_from_message(message: dict) -> dict | None:
    """Read structured output from either documented Vapi location."""
    analysis = message.get("analysis") or {}
    structured = analysis.get("structuredData")
    if isinstance(structured, dict):
        return structured
    if isinstance(structured, str) and structured.strip():
        try:
            parsed = json.loads(structured)
        except json.JSONDecodeError:
            return {"_malformed": structured}
        if isinstance(parsed, dict):
            return parsed
    artifact = message.get("artifact") or {}
    outputs = artifact.get("structuredOutputs")
    if isinstance(outputs, dict):
        for value in outputs.values():
            if isinstance(value, dict) and isinstance(value.get("result"), dict):
                return value["result"]
            if isinstance(value, dict) and "availability_status" in value:
                return value
    if isinstance(outputs, list):
        for value in outputs:
            if isinstance(value, dict) and isinstance(value.get("result"), dict):
                return value["result"]
    return None


def safe_validate_provider(raw: object) -> dict | str | None:
    if raw is None:
        return None
    if isinstance(raw, dict):
        if "_malformed" in raw:
            return str(raw["_malformed"])
        return raw
    if isinstance(raw, str):
        return raw
    return None


# Imported for tests that want to assert validation behavior stays explicit.
__all__ = [
    "ExtractedAvailability",
    "ExtractionInput",
    "extract_availability",
    "provider_payload_from_message",
    "user_text_from_messages",
]
