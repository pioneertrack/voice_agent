"""Vapi outbound calls.

The request shape follows the current Create Call API: POST https://api.vapi.ai/call
with assistantId or a transient assistant, phoneNumberId, and customer.
"""

from __future__ import annotations

from typing import Any

import httpx

from app.core.config import Settings
from app.core.errors import ProviderError, ProviderTimeoutError
from app.core.logging import get_logger
from app.core.security import redact
from app.services.voice.base import OutboundCallRequest, OutboundCallResult
from app.services.voice.prompt import transient_assistant

logger = get_logger(__name__)


class VapiVoiceProvider:
    name = "vapi"
    simulated = False

    def __init__(self, settings: Settings, client: Any | None = None) -> None:
        self._settings = settings
        self._client = client

    def create_outbound_call(self, request: OutboundCallRequest) -> OutboundCallResult:
        payload = self._payload(request)
        headers = {
            "Authorization": f"Bearer {self._settings.vapi_api_key}",
            "Content-Type": "application/json",
        }
        url = f"{self._settings.vapi_base_url}/call"
        try:
            response = self._post(url, payload, headers)
        except httpx.TimeoutException as exc:
            raise ProviderTimeoutError(
                "Vapi did not respond before the configured timeout. No result was assumed."
            ) from exc
        except httpx.HTTPError as exc:
            raise ProviderError("The call to Vapi failed before a response was received.") from exc
        if response.status_code >= 400:
            detail = redact(
                response.text[:500],
                [self._settings.vapi_api_key, self._settings.vapi_webhook_secret],
            )
            raise ProviderError(
                f"Vapi rejected the call ({response.status_code}).",
                details={"provider_status": response.status_code, "provider_body": detail},
            )
        try:
            body = response.json()
        except ValueError as exc:
            raise ProviderError("Vapi returned a response that was not JSON.") from exc
        call_id = body.get("id")
        if not call_id:
            raise ProviderError("Vapi did not return a call id.")
        logger.info(
            "vapi call created provider_call_id=%s internal_call_id=%s",
            call_id,
            request.internal_call_id,
        )
        return OutboundCallResult(
            provider_call_id=str(call_id),
            status=str(body.get("status") or "queued"),
            simulated=False,
        )

    def _payload(self, request: OutboundCallRequest) -> dict:
        variables = {
            "technician_name": request.technician_name,
            "technician_id": request.technician_id,
            "company_name": request.company_name,
            "job_description": request.job_description,
            "proposed_date": request.proposed_date,
            "proposed_time_window": request.proposed_time_window,
            "preferred_language": request.preferred_language or "en",
        }
        customer = {
            "number": request.phone_number,
            "name": request.technician_name,
            "externalId": request.internal_call_id,
        }
        if self._settings.vapi_use_transient_assistant:
            return {
                "assistant": transient_assistant(
                    self._settings.vapi_server_url,
                    self._settings.vapi_webhook_secret,
                    variables,
                ),
                "phoneNumberId": self._settings.vapi_phone_number_id,
                "customer": customer,
                "name": f"outreach-{request.technician_id}"[:40],
            }
        return {
            "assistantId": self._settings.vapi_assistant_id,
            "phoneNumberId": self._settings.vapi_phone_number_id,
            "customer": customer,
            "assistantOverrides": {
                "variableValues": variables,
                "metadata": {
                    "internalCallId": request.internal_call_id,
                    "campaignId": request.campaign_id,
                    "technicianId": request.technician_id,
                },
            },
            "name": f"outreach-{request.technician_id}"[:40],
        }

    def _post(self, url: str, payload: dict, headers: dict):
        if self._client is not None:
            return self._client.post(url, json=payload, headers=headers, timeout=self._settings.vapi_timeout_seconds)
        with httpx.Client(timeout=self._settings.vapi_timeout_seconds) as client:
            return client.post(url, json=payload, headers=headers)
