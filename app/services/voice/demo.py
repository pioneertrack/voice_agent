"""Simulated voice provider. It never opens a network connection."""

from __future__ import annotations

from app.services.voice.base import OutboundCallRequest, OutboundCallResult


class DemoVoiceProvider:
    name = "demo"
    simulated = True

    def create_outbound_call(self, request: OutboundCallRequest) -> OutboundCallResult:
        return OutboundCallResult(
            provider_call_id=f"demo-{request.internal_call_id}",
            status="queued",
            simulated=True,
        )
