"""Synthetic technicians and the webhook payloads the demo replays.

Phone numbers use the 555-0100 fictional range. None of them are dialed.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

DEMO_TECHNICIANS: list[dict[str, str]] = [
    {
        "technician_id": "tech-1001",
        "name": "Avery Chen",
        "phone_number": "+15555550101",
        "email": "avery.chen@example.com",
        "preferred_language": "en",
        "scenario": "confirmed",
    },
    {
        "technician_id": "tech-1002",
        "name": "Blake Ortiz",
        "phone_number": "+15555550102",
        "email": "blake.ortiz@example.com",
        "preferred_language": "en",
        "scenario": "unavailable",
    },
    {
        "technician_id": "tech-1003",
        "name": "Casey Nguyen",
        "phone_number": "+15555550103",
        "email": "casey.nguyen@example.com",
        "preferred_language": "en",
        "scenario": "callback",
    },
    {
        "technician_id": "tech-1004",
        "name": "Drew Patel",
        "phone_number": "+15555550104",
        "email": "drew.patel@example.com",
        "preferred_language": "en",
        "scenario": "ambiguous",
    },
    {
        "technician_id": "tech-1005",
        "name": "Ellis Brooks",
        "phone_number": "+15555550105",
        "email": "ellis.brooks@example.com",
        "preferred_language": "en",
        "scenario": "unanswered",
    },
]


def build_demo_message(
    *,
    scenario: str,
    internal_call_id: str,
    provider_call_id: str,
    technician_name: str,
    phone_number: str,
    proposed_date: str,
    now: datetime,
) -> dict:
    """Return a Vapi-shaped server message for one simulated call."""
    ended = now.astimezone(UTC)
    started = ended - timedelta(minutes=2)
    user_line, reason, structured, include_user = _scenario_content(scenario, proposed_date)
    messages = [
        {
            "role": "assistant",
            "message": (
                "Hello, this is the automated scheduling assistant calling on behalf of "
                "Northline Field Services. Is now a good time for a quick question?"
            ),
        }
    ]
    if include_user and user_line:
        messages.append({"role": "user", "message": user_line})
    artifact: dict[str, object] = {"messages": messages, "transcript": _transcript(messages)}
    analysis: dict[str, object]
    if scenario == "ambiguous" and structured is not None:
        artifact["structuredOutputs"] = {"demo-output": {"name": "technician_availability", "result": structured}}
        analysis = {"summary": "Provider summary is not used as confirmation."}
    else:
        analysis = {"summary": "Simulated call.", "structuredData": structured or {}}
    return {
        "type": "end-of-call-report",
        "endedReason": reason,
        "startedAt": started.isoformat().replace("+00:00", "Z"),
        "endedAt": ended.isoformat().replace("+00:00", "Z"),
        "cost": 0.0,
        "call": {"id": provider_call_id, "status": "ended"},
        "customer": {
            "number": phone_number,
            "name": technician_name,
            "externalId": internal_call_id,
        },
        "analysis": analysis,
        "artifact": artifact,
    }


def _scenario_content(scenario: str, proposed_date: str) -> tuple[str, str, dict | None, bool]:
    if scenario == "unavailable":
        return (
            "No, I can't take anything next week.",
            "customer-ended-call",
            {
                "availability_status": "unavailable",
                "available_date": "",
                "available_time_window": "",
                "job_acceptance": "declined",
                "callback_requested": False,
                "summary": "Declined.",
                "evidence": "No, I can't take anything next week.",
            },
            True,
        )
    if scenario == "callback":
        return (
            "I'm on a job right now. Please call me tomorrow afternoon.",
            "assistant-ended-call",
            {
                "availability_status": "callback_requested",
                "available_date": "",
                "job_acceptance": "not_discussed",
                "callback_requested": True,
                "summary": "Asked for a callback.",
                "evidence": "Please call me tomorrow afternoon.",
            },
            True,
        )
    if scenario == "ambiguous":
        return (
            "Maybe. I'm not sure.",
            "customer-ended-call",
            {
                "availability_status": "confirmed",
                "available_date": proposed_date,
                "available_time_window": "12:00-17:00",
                "job_acceptance": "accepted",
                "callback_requested": False,
                "summary": "This structured status overstates the answer.",
                "evidence": "Maybe.",
            },
            True,
        )
    if scenario == "unanswered":
        return ("", "customer-did-not-answer", None, False)
    return (
        "Yes, Tuesday afternoon works and I can take the job.",
        "assistant-ended-call",
        {
            "availability_status": "confirmed",
            "available_date": proposed_date,
            "available_time_window": "12:00-17:00",
            "job_acceptance": "accepted",
            "callback_requested": False,
            "summary": "Confirmed.",
            "evidence": "Yes, Tuesday afternoon works and I can take the job.",
        },
        True,
    )


def _transcript(messages: list[dict]) -> str:
    lines = []
    for item in messages:
        speaker = "AI" if item["role"] == "assistant" else "User"
        lines.append(f"{speaker}: {item['message']}")
    return "\n".join(lines)
