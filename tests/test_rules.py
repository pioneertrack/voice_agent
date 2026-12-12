import pytest

from app.core.errors import DuplicateSheetRow
from app.core.phones import normalize_phone
from app.core.security import redact, verify_vapi_webhook
from app.schemas.enums import CallStatus
from app.services.outreach.states import can_transition, classify_ended_reason, retry_delay_seconds
from app.services.sheets.table import index_rows, merge_row


def test_call_status_does_not_move_backward():
    assert can_transition(CallStatus.RINGING.value, CallStatus.IN_PROGRESS.value)
    assert not can_transition(CallStatus.IN_PROGRESS.value, CallStatus.RINGING.value)
    assert not can_transition(CallStatus.COMPLETED.value, CallStatus.RINGING.value)
    assert can_transition(CallStatus.IN_PROGRESS.value, CallStatus.COMPLETED.value)


def test_ended_reasons():
    assert classify_ended_reason("customer-did-not-answer").value == "unanswered"
    assert classify_ended_reason("customer-busy").value == "busy"
    assert classify_ended_reason("voicemail").value == "voicemail"
    assert classify_ended_reason("twilio-failed-to-connect-call").value == "failed"
    assert classify_ended_reason("assistant-ended-call") is None


def test_retry_backoff_is_bounded():
    assert retry_delay_seconds(1, 300, 3600) == 300
    assert retry_delay_seconds(2, 300, 3600) == 600
    assert retry_delay_seconds(3, 300, 3600) == 1200
    assert retry_delay_seconds(8, 300, 1000) == 1000


def test_sheet_merge_preserves_contact_columns():
    headers = ["technician_id", "name", "phone_number", "call_status"]
    merged = merge_row(headers, ["tech-1", "Avery", "+15555550101", "not_called"], {"call_status": "completed"})
    assert merged == ["tech-1", "Avery", "+15555550101", "completed"]


def test_duplicate_technician_ids_are_rejected():
    headers = ["technician_id", "name"]
    with pytest.raises(DuplicateSheetRow):
        index_rows(headers, [["tech-1", "A"], ["tech-1", "B"]])


def test_phone_normalization():
    assert normalize_phone("(555) 555-0101") == "+15555550101"
    assert normalize_phone("+44 20 7946 0991") == "+442079460991"


def test_webhook_auth_and_redaction():
    assert verify_vapi_webhook(
        authorization="Bearer webhook-secret-value",
        vapi_secret_header=None,
        expected_secret="webhook-secret-value",
    )
    assert verify_vapi_webhook(
        authorization=None,
        vapi_secret_header="webhook-secret-value",
        expected_secret="webhook-secret-value",
    )
    assert not verify_vapi_webhook(
        authorization="Bearer wrong",
        vapi_secret_header=None,
        expected_secret="webhook-secret-value",
    )
    assert redact("Authorization: Bearer webhook-secret-value", ["webhook-secret-value"]) == (
        "Authorization: Bearer [REDACTED]"
    )
