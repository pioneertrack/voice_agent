"""Assistant copy and the saved-assistant configuration exported for Vapi.

Variable values are supplied per call through ``assistantOverrides.variableValues``.
The server URL is intentionally absent here. Putting it on the create-call
request causes Vapi to withhold webhook credentials for organizations created
on or after 2026-09-23. Configure the server URL on the saved assistant.
"""

from __future__ import annotations

SYSTEM_PROMPT = """You are an automated scheduling assistant calling a technician on behalf of {{company_name}}.
You are not a human. Never claim to be a person, and identify yourself as an automated assistant if asked.

The work you are asking about is {{job_description}}.
The proposed date is {{proposed_date}}.
The proposed time window is {{proposed_time_window}}.
The technician's name is {{technician_name}}.

Conduct a short, professional call:
- Ask whether now is a good time. If the technician is busy, offer to record a callback time and end the call.
- If they can talk, ask whether they are available on the proposed date and whether they accept this work.
- If the answer is vague, ask one clarifying question about the date or the time of day.
- Accept natural answers such as yes, no, maybe, a morning or afternoon window, or a request to be called tomorrow.
- Do not ask for personal information, payment details, or government identifiers.
- Do not promise that a job, a payment, or an assignment is confirmed.
  Say that the response will be recorded and a coordinator will follow up if needed.
- If they decline, thank them and end the call.
- When you have a clear answer, thank them, say goodbye, and use the end-call tool.

If a preferred language is provided ({{preferred_language}}) and you can speak it, use that language.
Otherwise continue in English.
"""

FIRST_MESSAGE = (
    "Hello, this is the automated scheduling assistant calling on behalf of {{company_name}}. "
    "We're checking technician availability for upcoming work. Is now a good time for a quick question?"
)

STRUCTURED_SCHEMA = {
    "type": "object",
    "description": "Scheduling facts explicitly stated by the technician.",
    "properties": {
        "availability_status": {
            "type": "string",
            "enum": ["confirmed", "tentative", "unavailable", "callback_requested", "unclear"],
            "description": "Use confirmed only when the technician clearly accepted a specific date.",
        },
        "available_date": {
            "type": "string",
            "description": "YYYY-MM-DD if the technician stated a date, otherwise an empty string.",
        },
        "available_time_window": {
            "type": "string",
            "description": "A window such as 12:00-17:00, morning, afternoon, or evening. Empty if unstated.",
        },
        "job_acceptance": {
            "type": "string",
            "enum": ["accepted", "declined", "unsure", "not_discussed"],
        },
        "callback_requested": {"type": "boolean"},
        "callback_time": {
            "type": "string",
            "description": "ISO 8601 datetime if they asked for a callback, otherwise empty.",
        },
        "summary": {"type": "string"},
        "evidence": {
            "type": "string",
            "description": "A short verbatim quote from the technician, not a paraphrase.",
        },
    },
    "required": [
        "availability_status",
        "job_acceptance",
        "callback_requested",
        "summary",
        "evidence",
    ],
}


def build_assistant_body(*, server_url: str | None = None) -> dict:
    """Body for a saved Vapi assistant.

    ``server_url`` is included only when the caller explicitly passes one, and
    it never contains a secret. Attach the Bearer credential in the dashboard.
    """
    body: dict = {
        "name": "Technician availability assistant",
        "firstMessage": FIRST_MESSAGE,
        "firstMessageMode": "assistant-speaks-first",
        "endCallMessage": "Thank you. I have recorded your response. Goodbye.",
        "maxDurationSeconds": 180,
        "serverMessages": ["status-update", "end-of-call-report"],
        "model": {
            "provider": "openai",
            "model": "gpt-4.1",
            "messages": [{"role": "system", "content": SYSTEM_PROMPT}],
            "tools": [
                {
                    "type": "endCall",
                    "messages": [
                        {
                            "type": "request-start",
                            "content": "Thank you. I have recorded your response. Goodbye.",
                        }
                    ],
                }
            ],
        },
        "analysisPlan": {
            "structuredDataPlan": {
                "enabled": True,
                "timeoutSeconds": 15,
                "schema": STRUCTURED_SCHEMA,
            }
        },
        "artifactPlan": {
            "recordingEnabled": False,
            "structuredOutputs": [
                {
                    "name": "technician_availability",
                    "type": "ai",
                    "description": "Availability facts stated by the technician during the call.",
                    "schema": STRUCTURED_SCHEMA,
                }
            ],
        },
    }
    if server_url:
        body["server"] = {"url": server_url, "timeoutSeconds": 20}
    return body


def transient_assistant(server_url: str, webhook_secret: str, variable_values: dict[str, str]) -> dict:
    """Inline assistant for callers who opt in with VAPI_USE_TRANSIENT_ASSISTANT.

    Vapi does not attach organization webhook credentials to a server URL that
    arrives on the API request. The documented workaround used here is
    ``server.headers``.
    """
    body = build_assistant_body(server_url=server_url)
    body["server"]["headers"] = {"Authorization": f"Bearer {webhook_secret}"}
    body["variableValues"] = variable_values
    return body
