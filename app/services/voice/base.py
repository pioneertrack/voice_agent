"""Voice-provider boundary. The outreach service depends on this, not on Vapi."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol


@dataclass(frozen=True)
class OutboundCallRequest:
    internal_call_id: str
    campaign_id: str
    technician_id: str
    technician_name: str
    phone_number: str
    company_name: str
    job_description: str
    proposed_date: str
    proposed_time_window: str
    preferred_language: str


@dataclass(frozen=True)
class OutboundCallResult:
    provider_call_id: str
    status: str
    simulated: bool


class VoiceProvider(Protocol):
    name: str
    simulated: bool

    def create_outbound_call(self, request: OutboundCallRequest) -> OutboundCallResult: ...
