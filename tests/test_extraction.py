from datetime import UTC, datetime

from app.schemas.enums import AvailabilityStatus, Outcome
from app.services.extraction.dates import parse_spoken_date, parse_time_window
from app.services.extraction.extractor import (
    ExtractionInput,
    extract_availability,
    provider_payload_from_message,
)

NOW = datetime(2026, 10, 22, 15, 0, tzinfo=UTC)
PROPOSED = datetime(2026, 10, 27).date()


def extract(text: str, provider=None, proposed=PROPOSED, no_conversation=None):
    return extract_availability(
        ExtractionInput(
            technician_id="tech-1",
            call_id="call-1",
            proposed_date=proposed,
            proposed_time_window="08:00-17:00",
            provider_structured=provider,
            transcript_user_text=text,
            ended_reason="assistant-ended-call",
            now=NOW,
            timezone_name="America/New_York",
            no_conversation=no_conversation,
        )
    )


def test_yes_confirms_the_proposed_date():
    result = extract("Yes")
    assert result.outcome == Outcome.CONFIRMED_AVAILABLE
    assert result.availability_status == AvailabilityStatus.CONFIRMED
    assert result.available_date == "2026-10-27"
    assert result.manual_review_required is False


def test_no_is_unavailable_and_not_confirmed():
    result = extract("No, I can't take anything next week.")
    assert result.outcome == Outcome.UNAVAILABLE
    assert result.availability_status == AvailabilityStatus.UNAVAILABLE
    assert result.job_acceptance.value == "declined"
    assert result.manual_review_required is False


def test_maybe_is_not_confirmed():
    result = extract("Maybe")
    assert result.availability_status != AvailabilityStatus.CONFIRMED
    assert result.outcome == Outcome.TENTATIVE
    assert result.manual_review_required is True


def test_afternoon_uses_the_proposed_date():
    result = extract("I can do the afternoon")
    assert result.outcome == Outcome.CONFIRMED_AVAILABLE
    assert result.available_date == "2026-10-27"
    assert result.available_time_window == "12:00-17:00"


def test_call_me_tomorrow_requests_a_callback():
    result = extract("Please call me tomorrow")
    assert result.outcome == Outcome.CALLBACK_REQUESTED
    assert result.availability_status != AvailabilityStatus.CONFIRMED
    assert result.callback_requested is True
    assert result.callback_time is not None
    assert result.callback_time.date().isoformat() == "2026-10-23"


def test_contradiction_is_not_confirmed():
    result = extract("Yes. Actually, no, I can't.")
    assert result.availability_status != AvailabilityStatus.CONFIRMED
    assert result.manual_review_required is True
    assert result.outcome == Outcome.NEEDS_REVIEW


def test_provider_confirmation_cannot_override_a_vague_transcript():
    result = extract(
        "Maybe. I'm not sure. Can you call me tomorrow?",
        provider={
            "availability_status": "confirmed",
            "available_date": "2026-10-27",
            "job_acceptance": "accepted",
            "callback_requested": False,
        },
    )
    assert result.availability_status != AvailabilityStatus.CONFIRMED
    assert result.manual_review_required is True


def test_malformed_provider_json_is_ignored():
    result = extract("Yes", provider="{not json")
    assert result.outcome == Outcome.CONFIRMED_AVAILABLE


def test_past_date_is_not_confirmed():
    result = extract("Yes, I am available on 2026-10-01")
    assert result.availability_status != AvailabilityStatus.CONFIRMED
    assert result.manual_review_required is True


def test_named_dates_and_windows():
    today = datetime(2026, 10, 22, tzinfo=UTC).date()
    spoken, in_past = parse_spoken_date("Tuesday afternoon", today=today, proposed=PROPOSED)
    assert spoken.isoformat() == "2026-10-27"
    assert in_past is False
    assert parse_time_window("from 2 to 4 pm") == "14:00-16:00"


def test_structured_output_shape():
    message = {
        "analysis": {},
        "artifact": {
            "structuredOutputs": {
                "abc": {
                    "name": "technician_availability",
                    "result": {"availability_status": "unavailable"},
                }
            }
        },
    }
    assert provider_payload_from_message(message)["availability_status"] == "unavailable"


def test_unanswered_has_no_availability():
    result = extract("", no_conversation=Outcome.UNANSWERED)
    assert result.outcome == Outcome.UNANSWERED
    assert result.availability_status == AvailabilityStatus.UNKNOWN
    assert result.evidence_excerpt is None
