"""Normalize Vapi server-message payloads.

Documented body shape: ``{"message": {"type": "...", "call": {...}, ...}}``.
"""

from __future__ import annotations

from datetime import UTC, datetime

from app.services.extraction.extractor import provider_payload_from_message, user_text_from_messages


def unwrap_message(payload: dict) -> dict:
    message = payload.get("message")
    if isinstance(message, dict):
        return message
    return payload


def _mapping(value: object) -> dict:
    return value if isinstance(value, dict) else {}


def provider_call_id(message: dict) -> str | None:
    value = _mapping(message.get("call")).get("id")
    return str(value) if value else None


def external_call_id(message: dict) -> str | None:
    call = _mapping(message.get("call"))
    customer = _mapping(message.get("customer"))
    nested = _mapping(call.get("customer"))
    for source in (customer, nested):
        external = source.get("externalId")
        if external:
            return str(external)
    metadata = _mapping(_mapping(message.get("assistant")).get("metadata"))
    internal = metadata.get("internalCallId")
    return str(internal) if internal else None


def event_key(message: dict) -> str:
    kind = str(message.get("type") or "unknown")
    call_id = provider_call_id(message) or external_call_id(message) or "unknown"
    if kind == "status-update":
        status = str(message.get("status") or "")
        return f"{call_id}:status-update:{status}"
    if kind == "end-of-call-report":
        return f"{call_id}:end-of-call-report"
    return f"{call_id}:{kind}"


def ended_reason(message: dict) -> str | None:
    if message.get("endedReason"):
        return str(message["endedReason"])
    reason = _mapping(message.get("call")).get("endedReason")
    return str(reason) if reason else None


def user_speech(message: dict) -> str:
    artifact = _mapping(message.get("artifact"))
    messages = artifact.get("messages")
    if not isinstance(messages, list):
        artifact = _mapping(_mapping(message.get("call")).get("artifact")) or artifact
        messages = artifact.get("messages")
    transcript = artifact.get("transcript") if isinstance(artifact.get("transcript"), str) else None
    return user_text_from_messages(messages if isinstance(messages, list) else None, transcript)


def structured_data(message: dict) -> dict | str | None:
    raw = provider_payload_from_message(message)
    if isinstance(raw, dict) and "_malformed" in raw:
        return str(raw["_malformed"])
    return raw


def parse_timestamp(value: object) -> datetime | None:
    if value is None or value == "":
        return None
    if isinstance(value, (int, float)):
        seconds = value / 1000 if value > 10_000_000_000 else value
        return datetime.fromtimestamp(seconds, UTC)
    text = str(value).strip()
    if not text:
        return None
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        return parsed.replace(tzinfo=UTC)
    return parsed.astimezone(UTC)


def call_window(message: dict) -> tuple[datetime | None, datetime | None]:
    started = parse_timestamp(message.get("startedAt"))
    ended = parse_timestamp(message.get("endedAt"))
    call = _mapping(message.get("call"))
    if started is None:
        started = parse_timestamp(call.get("startedAt"))
    if ended is None:
        ended = parse_timestamp(call.get("endedAt"))
    return started, ended


def call_cost(message: dict) -> str | None:
    cost = message.get("cost")
    if cost is None:
        cost = _mapping(message.get("call")).get("cost")
    if isinstance(cost, (int, float)):
        return f"{cost:.4f}"
    if isinstance(cost, str) and cost.strip():
        return cost.strip()[:32]
    return None
