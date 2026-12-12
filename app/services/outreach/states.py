"""Call progress rules and retry delay."""

from __future__ import annotations

from app.schemas.enums import TERMINAL_CALL_STATUSES, CallStatus, Outcome

_RANK = {
    CallStatus.PENDING: 0,
    CallStatus.DISPATCHING: 1,
    CallStatus.QUEUED: 2,
    CallStatus.RINGING: 3,
    CallStatus.IN_PROGRESS: 4,
    CallStatus.AWAITING_REPORT: 5,
}

_UNANSWERED_REASONS = {
    "customer-did-not-answer",
    "call.forwarding.no-answer",
}
_BUSY_REASONS = {
    "customer-busy",
    "call.forwarding.operator-busy",
}
_VOICEMAIL_REASONS = {"voicemail"}
_NORMAL_END_REASONS = {
    "assistant-ended-call",
    "assistant-ended-call-after-message-spoken",
    "assistant-ended-call-with-hangup-task",
    "assistant-said-end-call-phrase",
    "customer-ended-call",
    "exceeded-max-duration",
    "silence-timed-out",
    "vonage-completed",
    "call.in-progress.twilio-completed-call",
    "call.in-progress.sip-completed-call",
}


def can_transition(current: str, new: str) -> bool:
    if current == new:
        return True
    try:
        current_status = CallStatus(current)
        new_status = CallStatus(new)
    except ValueError:
        return False
    if current_status in TERMINAL_CALL_STATUSES:
        return False
    if new_status in TERMINAL_CALL_STATUSES:
        return True
    return _RANK.get(new_status, -1) >= _RANK.get(current_status, -1)


def classify_ended_reason(reason: str | None) -> Outcome | None:
    """Map a Vapi endedReason to a no-conversation outcome.

    Returns None when the call may have contained a conversation and the
    transcript still needs to be read.
    """
    if not reason:
        return None
    if reason in _UNANSWERED_REASONS:
        return Outcome.UNANSWERED
    if reason in _BUSY_REASONS:
        return Outcome.BUSY
    if reason in _VOICEMAIL_REASONS:
        return Outcome.VOICEMAIL
    if reason in _NORMAL_END_REASONS:
        return None
    if (
        reason.startswith("call.start.error")
        or reason.startswith("pipeline-error")
        or reason.startswith("call.in-progress.error")
        or "failed" in reason
        or reason.endswith("-error")
    ):
        return Outcome.FAILED
    return None


def terminal_status_for_outcome(outcome: Outcome) -> CallStatus:
    mapping = {
        Outcome.UNANSWERED: CallStatus.UNANSWERED,
        Outcome.BUSY: CallStatus.BUSY,
        Outcome.VOICEMAIL: CallStatus.VOICEMAIL,
        Outcome.FAILED: CallStatus.FAILED,
    }
    return mapping.get(outcome, CallStatus.COMPLETED)


def provider_status_to_call_status(status: str | None) -> CallStatus:
    normalized = (status or "").lower()
    if normalized in {"scheduled", "queued"}:
        return CallStatus.QUEUED
    if normalized == "ringing":
        return CallStatus.RINGING
    if normalized in {"in-progress", "forwarding"}:
        return CallStatus.IN_PROGRESS
    if normalized == "ended":
        return CallStatus.AWAITING_REPORT
    return CallStatus.QUEUED


def retry_delay_seconds(failed_attempt: int, base_seconds: int, cap_seconds: int) -> int:
    attempt = max(1, failed_attempt)
    delay = base_seconds * (2 ** (attempt - 1))
    return min(cap_seconds, delay)
