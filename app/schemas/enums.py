"""Shared enumerations. Confirmation is a status, never a guess."""

from __future__ import annotations

from enum import StrEnum


class AvailabilityStatus(StrEnum):
    UNKNOWN = "unknown"
    CONFIRMED = "confirmed"
    TENTATIVE = "tentative"
    UNAVAILABLE = "unavailable"
    CALLBACK_REQUESTED = "callback_requested"


class JobAcceptance(StrEnum):
    ACCEPTED = "accepted"
    DECLINED = "declined"
    UNSURE = "unsure"
    NOT_DISCUSSED = "not_discussed"


class CallStatus(StrEnum):
    NOT_CALLED = "not_called"
    PENDING = "pending"
    DISPATCHING = "dispatching"
    QUEUED = "queued"
    RINGING = "ringing"
    IN_PROGRESS = "in_progress"
    AWAITING_REPORT = "awaiting_report"
    COMPLETED = "completed"
    UNANSWERED = "unanswered"
    BUSY = "busy"
    VOICEMAIL = "voicemail"
    FAILED = "failed"
    CANCELLED = "cancelled"


class Outcome(StrEnum):
    CONFIRMED_AVAILABLE = "confirmed_available"
    TENTATIVE = "tentative"
    UNAVAILABLE = "unavailable"
    CALLBACK_REQUESTED = "callback_requested"
    UNANSWERED = "unanswered"
    BUSY = "busy"
    VOICEMAIL = "voicemail"
    FAILED = "failed"
    NEEDS_REVIEW = "needs_review"


class CampaignStatus(StrEnum):
    DRAFT = "draft"
    RUNNING = "running"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


class SyncStatus(StrEnum):
    PENDING = "pending"
    SYNCED = "synced"
    FAILED = "failed"
    SKIPPED = "skipped"


class ReviewStatus(StrEnum):
    NOT_REQUIRED = "not_required"
    PENDING = "pending"
    APPROVED = "approved"
    CORRECTED = "corrected"


TERMINAL_CALL_STATUSES = {
    CallStatus.COMPLETED,
    CallStatus.UNANSWERED,
    CallStatus.BUSY,
    CallStatus.VOICEMAIL,
    CallStatus.FAILED,
    CallStatus.CANCELLED,
}

RETRYABLE_CALL_STATUSES = {
    CallStatus.UNANSWERED,
    CallStatus.BUSY,
    CallStatus.VOICEMAIL,
    CallStatus.FAILED,
}

NO_CONVERSATION_OUTCOMES = {
    Outcome.UNANSWERED,
    Outcome.BUSY,
    Outcome.VOICEMAIL,
    Outcome.FAILED,
}
