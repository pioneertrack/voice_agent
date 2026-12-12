from datetime import UTC, datetime

import httpx
import pytest
from fastapi.testclient import TestClient

from app.core.clock import FrozenClock
from app.core.errors import ProviderTimeoutError
from app.main import create_app
from app.models.entities import Technician
from app.schemas.enums import AvailabilityStatus, CallStatus, JobAcceptance, SyncStatus
from app.services.sheets.memory import MemorySheetsService
from app.services.voice.base import OutboundCallRequest, OutboundCallResult
from app.services.voice.demo import DemoVoiceProvider
from app.services.voice.vapi import VapiVoiceProvider
from tests.conftest import make_settings


class SpyVoice:
    name = "spy"
    simulated = False

    def __init__(self, error: Exception | None = None) -> None:
        self.calls = []
        self.error = error

    def create_outbound_call(self, request):
        self.calls.append(request)
        if self.error:
            raise self.error
        return OutboundCallResult(
            provider_call_id=f"prov-{request.internal_call_id}",
            status="queued",
            simulated=False,
        )


def test_health_and_demo_campaign(client, sheets):
    health = client.get("/health")
    assert health.status_code == 200
    assert health.json()["demo_mode"] is True
    denied = client.post("/api/demo/run")
    assert denied.status_code == 401
    started = client.post("/api/demo/run", headers={"X-API-Key": "test-api-key-value"})
    assert started.status_code == 200
    body = started.json()
    assert body["simulated"] is True
    assert body["dispatched"] == 5
    dashboard = client.get("/api/dashboard").json()
    assert dashboard["mode"]["label"] == "Demonstration data"
    assert dashboard["totals"]["confirmed_available"] == 1
    assert dashboard["totals"]["unavailable"] == 1
    assert dashboard["totals"]["callbacks"] == 1
    assert dashboard["totals"]["calls_unanswered"] == 1
    assert dashboard["totals"]["manual_review"] >= 1
    confirmed = next(row for row in dashboard["technicians"] if row["technician_id"] == "tech-1001")
    assert confirmed["availability_status"] == "confirmed"
    assert confirmed["is_synthetic"] is True
    ambiguous = next(row for row in dashboard["technicians"] if row["technician_id"] == "tech-1004")
    assert ambiguous["availability_status"] != "confirmed"
    assert ambiguous["manual_review_required"] is True
    sheet = {row["technician_id"]: row for row in sheets.snapshot()}
    assert sheet["tech-1001"]["availability_status"] == "confirmed"
    assert sheet["tech-1001"]["name"] == "Avery Chen"
    replay = client.post(
        "/api/demo/replay",
        headers={"X-API-Key": "test-api-key-value"},
        json={"call_id": dashboard["activity"][0]["id"]},
    )
    assert replay.status_code == 200
    assert replay.json()["duplicate"] is True
    assert sheets.write_count == 5


def test_duplicate_webhook_does_not_change_the_result(client):
    client.post("/api/demo/run", headers={"X-API-Key": "test-api-key-value"})
    dashboard = client.get("/api/dashboard").json()
    call_id = next(item["id"] for item in dashboard["activity"] if item["technician_id"] == "tech-1002")
    sample = client.get(
        f"/api/demo/sample-webhook?call_id={call_id}",
        headers={"X-API-Key": "test-api-key-value"},
    )
    payload = sample.json()
    headers = {"Authorization": "Bearer webhook-secret-value"}
    first = client.post("/webhooks/vapi", json=payload, headers=headers)
    second = client.post("/webhooks/vapi", json=payload, headers=headers)
    assert first.json()["duplicate"] is True
    assert second.json()["duplicate"] is True
    rejected = client.post("/webhooks/vapi", json=payload)
    assert rejected.status_code == 401


def test_api_validation(client):
    response = client.post(
        "/api/campaigns",
        headers={"X-API-Key": "test-api-key-value"},
        json={"name": ""},
    )
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "validation_error"


def test_review_can_correct_a_vague_result(client):
    client.post("/api/demo/run", headers={"X-API-Key": "test-api-key-value"})
    dashboard = client.get("/api/dashboard").json()
    ambiguous = next(row for row in dashboard["technicians"] if row["technician_id"] == "tech-1004")
    corrected = client.post(
        f"/api/results/{ambiguous['latest_result_id']}/review",
        headers={"X-API-Key": "test-api-key-value"},
        json={
            "decision": "correct",
            "availability_status": "unavailable",
            "job_acceptance": "declined",
            "note": "Coordinator confirmed the decline.",
        },
    )
    assert corrected.status_code == 200
    assert corrected.json()["availability_status"] == "unavailable"
    assert corrected.json()["manual_review_required"] is False
    missing_date = client.post(
        f"/api/results/{ambiguous['latest_result_id']}/review",
        headers={"X-API-Key": "test-api-key-value"},
        json={"decision": "correct", "availability_status": "confirmed"},
    )
    assert missing_date.status_code == 422


def test_sheets_outage_is_recovered(client, sheets):
    sheets.fail_writes = 5
    started = client.post("/api/demo/run", headers={"X-API-Key": "test-api-key-value"})
    assert started.status_code == 200
    dashboard = client.get("/api/dashboard").json()
    assert dashboard["totals"]["sync_failures"] == 5
    assert dashboard["totals"]["confirmed_available"] == 1
    sheets.fail_writes = 0
    recovered = client.post("/api/sync/sheets", headers={"X-API-Key": "test-api-key-value"})
    assert recovered.json()["synced"] == 5
    assert sheets.snapshot()[0]["technician_id"]


def test_demo_mode_never_uses_the_real_provider(tmp_path, sheets):
    spy = SpyVoice()
    application = create_app(
        make_settings(tmp_path),
        sheets=sheets,
        voice=spy,
        clock=FrozenClock(datetime(2026, 10, 22, 15, 0, tzinfo=UTC)),
    )
    with TestClient(application) as test_client:
        response = test_client.post(
            "/api/campaigns",
            headers={"X-API-Key": "test-api-key-value"},
            json={"name": "Live looking", "simulate": False, "technician_ids": ["tech-1001"]},
        )
        campaign_id = response.json()["id"]
        assert response.json()["simulated"] is True
        started = test_client.post(
            f"/api/campaigns/{campaign_id}/start",
            headers={"X-API-Key": "test-api-key-value"},
            json={"confirm_real_calls": True},
        )
        assert started.status_code == 200
        assert started.json()["simulated"] is True
    assert spy.calls == []


def test_real_calls_require_confirmation_allowlist_and_concurrency(tmp_path):
    sheets = MemorySheetsService()
    spy = SpyVoice()
    settings = make_settings(
        tmp_path,
        demo_mode=False,
        allow_real_calls=True,
        authorized_test_numbers="+15555550101,+15555550102",
        vapi_api_key="vapi-test-key-value",
        vapi_assistant_id="assistant-1",
        vapi_phone_number_id="phone-1",
        demo_auto_complete=False,
        campaign_concurrency=1,
    )
    application = create_app(
        settings,
        sheets=sheets,
        voice=spy,
        clock=FrozenClock(datetime(2026, 10, 22, 15, 0, tzinfo=UTC)),
    )
    session = application.state.ctx.session_factory()
    now = datetime(2026, 10, 22, 15, 0, tzinfo=UTC)
    for technician_id, phone in (
        ("tech-a", "+15555550101"),
        ("tech-b", "+15555550102"),
        ("tech-c", "+15555550109"),
    ):
        session.add(
            Technician(
                technician_id=technician_id,
                name=technician_id,
                phone_number=phone,
                availability_status=AvailabilityStatus.UNKNOWN.value,
                job_acceptance=JobAcceptance.NOT_DISCUSSED.value,
                call_status=CallStatus.NOT_CALLED.value,
                call_attempt_count=0,
                manual_review_required=False,
                sheets_sync_status=SyncStatus.PENDING.value,
                source="sheet",
                is_synthetic=False,
                created_at=now,
                updated_at=now,
            )
        )
    session.commit()
    sheets.seed_contacts(
        [
            {"technician_id": "tech-a", "name": "A", "phone_number": "+15555550101"},
            {"technician_id": "tech-b", "name": "B", "phone_number": "+15555550102"},
            {"technician_id": "tech-c", "name": "C", "phone_number": "+15555550109"},
        ]
    )
    with TestClient(application) as test_client:
        created = test_client.post(
            "/api/campaigns",
            headers={"X-API-Key": "test-api-key-value"},
            json={
                "name": "Live test",
                "simulate": False,
                "technician_ids": ["tech-a", "tech-b"],
                "concurrency_limit": 1,
            },
        )
        campaign_id = created.json()["id"]
        blocked = test_client.post(
            f"/api/campaigns/{campaign_id}/start",
            headers={"X-API-Key": "test-api-key-value"},
            json={"confirm_real_calls": False},
        )
        assert blocked.status_code == 403
        assert spy.calls == []
        started = test_client.post(
            f"/api/campaigns/{campaign_id}/start",
            headers={"X-API-Key": "test-api-key-value"},
            json={"confirm_real_calls": True},
        )
        assert started.status_code == 200
        assert len(spy.calls) == 1
        assert started.json()["pending"] == 1
        provider_id = spy.calls[0].internal_call_id
        # The provider id is derived from the internal id; complete that call.
        call_id = spy.calls[0].internal_call_id
        payload = {
            "message": {
                "type": "end-of-call-report",
                "endedReason": "customer-did-not-answer",
                "call": {"id": f"prov-{call_id}"},
                "customer": {"externalId": call_id},
                "artifact": {"messages": []},
            }
        }
        webhook = test_client.post(
            "/webhooks/vapi",
            json=payload,
            headers={"X-Vapi-Secret": "webhook-secret-value"},
        )
        assert webhook.status_code == 200
        assert len(spy.calls) == 2
        _ = provider_id


def test_provider_timeout_is_recorded(tmp_path):
    sheets = MemorySheetsService()
    spy = SpyVoice(error=ProviderTimeoutError("Vapi did not respond before the configured timeout."))
    settings = make_settings(
        tmp_path,
        demo_mode=False,
        allow_real_calls=True,
        authorized_test_numbers="+15555550101",
        vapi_api_key="vapi-test-key-value",
        vapi_assistant_id="assistant-1",
        vapi_phone_number_id="phone-1",
        demo_auto_complete=False,
    )
    application = create_app(
        settings,
        sheets=sheets,
        voice=spy,
        clock=FrozenClock(datetime(2026, 10, 22, 15, 0, tzinfo=UTC)),
    )
    session = application.state.ctx.session_factory()
    now = datetime(2026, 10, 22, 15, 0, tzinfo=UTC)
    session.add(
        Technician(
            technician_id="tech-a",
            name="A",
            phone_number="+15555550101",
            availability_status=AvailabilityStatus.UNKNOWN.value,
            job_acceptance=JobAcceptance.NOT_DISCUSSED.value,
            call_status=CallStatus.NOT_CALLED.value,
            call_attempt_count=0,
            manual_review_required=False,
            sheets_sync_status=SyncStatus.PENDING.value,
            source="sheet",
            is_synthetic=False,
            created_at=now,
            updated_at=now,
        )
    )
    session.commit()
    sheets.seed_contacts([{"technician_id": "tech-a", "name": "A", "phone_number": "+15555550101"}])
    with TestClient(application) as test_client:
        created = test_client.post(
            "/api/campaigns",
            headers={"X-API-Key": "test-api-key-value"},
            json={"name": "Timeout", "simulate": False, "technician_ids": ["tech-a"]},
        )
        started = test_client.post(
            f"/api/campaigns/{created.json()['id']}/start",
            headers={"X-API-Key": "test-api-key-value"},
            json={"confirm_real_calls": True},
        )
        assert started.json()["failed"] == 1
        dashboard = test_client.get("/api/dashboard").json()
        assert dashboard["technicians"][0]["call_status"] == "failed"
        assert "timeout" in (dashboard["technicians"][0]["last_error"] or "").lower()


def test_retry_limit_and_cooldown(tmp_path):
    clock = FrozenClock(datetime(2026, 10, 22, 15, 0, tzinfo=UTC))
    sheets = MemorySheetsService()
    spy = SpyVoice()
    settings = make_settings(
        tmp_path,
        demo_mode=False,
        allow_real_calls=True,
        authorized_test_numbers="+15555550101",
        vapi_api_key="vapi-test-key-value",
        vapi_assistant_id="assistant-1",
        vapi_phone_number_id="phone-1",
        demo_auto_complete=False,
        max_call_attempts=2,
        retry_cooldown_seconds=300,
    )
    application = create_app(settings, sheets=sheets, voice=spy, clock=clock)
    session = application.state.ctx.session_factory()
    now = clock.now()
    session.add(
        Technician(
            technician_id="tech-a",
            name="A",
            phone_number="+15555550101",
            availability_status=AvailabilityStatus.UNKNOWN.value,
            job_acceptance=JobAcceptance.NOT_DISCUSSED.value,
            call_status=CallStatus.NOT_CALLED.value,
            call_attempt_count=0,
            manual_review_required=False,
            sheets_sync_status=SyncStatus.PENDING.value,
            source="sheet",
            is_synthetic=False,
            created_at=now,
            updated_at=now,
        )
    )
    session.commit()
    sheets.seed_contacts([{"technician_id": "tech-a", "name": "A", "phone_number": "+15555550101"}])
    headers = {"X-API-Key": "test-api-key-value"}
    with TestClient(application) as test_client:
        created = test_client.post(
            "/api/campaigns",
            headers=headers,
            json={
                "name": "Retry",
                "simulate": False,
                "technician_ids": ["tech-a"],
                "max_attempts": 2,
                "cooldown_seconds": 300,
            },
        )
        campaign_id = created.json()["id"]
        test_client.post(
            f"/api/campaigns/{campaign_id}/start",
            headers=headers,
            json={"confirm_real_calls": True},
        )
        call_id = spy.calls[0].internal_call_id
        test_client.post(
            "/webhooks/vapi",
            headers={"X-Vapi-Secret": "webhook-secret-value"},
            json={
                "message": {
                    "type": "end-of-call-report",
                    "endedReason": "customer-did-not-answer",
                    "call": {"id": f"prov-{call_id}"},
                    "customer": {"externalId": call_id},
                    "artifact": {"messages": []},
                }
            },
        )
        too_soon = test_client.post(f"/api/calls/{call_id}/retry", headers=headers)
        assert too_soon.status_code == 409
        clock.advance(300)
        retried = test_client.post(f"/api/calls/{call_id}/retry", headers=headers)
        assert retried.status_code == 200
        assert retried.json()["attempt_number"] == 2
        second_id = spy.calls[1].internal_call_id
        test_client.post(
            "/webhooks/vapi",
            headers={"X-Vapi-Secret": "webhook-secret-value"},
            json={
                "message": {
                    "type": "end-of-call-report",
                    "endedReason": "customer-busy",
                    "call": {"id": f"prov-{second_id}"},
                    "customer": {"externalId": second_id},
                    "artifact": {"messages": []},
                }
            },
        )
        clock.advance(1000)
        limited = test_client.post(f"/api/calls/{second_id}/retry", headers=headers)
        assert limited.status_code == 409


def test_vapi_payload_uses_documented_fields(tmp_path):
    class FakeResponse:
        status_code = 201
        text = ""

        def json(self):
            return {"id": "call-123", "status": "queued"}

    class FakeClient:
        def __init__(self):
            self.payload = None

        def post(self, url, json, headers, timeout):
            self.payload = json
            self.url = url
            self.headers = headers
            return FakeResponse()

    from app.services.voice.base import OutboundCallRequest

    settings = make_settings(
        tmp_path,
        vapi_api_key="vapi-test-key-value",
        vapi_assistant_id="assistant-1",
        vapi_phone_number_id="phone-1",
        vapi_webhook_secret="webhook-secret-value",
    )
    fake = FakeClient()
    provider = VapiVoiceProvider(settings, client=fake)
    provider.create_outbound_call(
        OutboundCallRequest(
            internal_call_id="internal-1",
            campaign_id="camp-1",
            technician_id="tech-1",
            technician_name="Avery",
            phone_number="+15555550101",
            company_name="Northline",
            job_description="a visit",
            proposed_date="2026-10-27",
            proposed_time_window="08:00-17:00",
            preferred_language="en",
        )
    )
    assert fake.url.endswith("/call")
    assert fake.payload["assistantId"] == "assistant-1"
    assert fake.payload["phoneNumberId"] == "phone-1"
    assert fake.payload["customer"]["externalId"] == "internal-1"
    assert "server" not in fake.payload["assistantOverrides"]
    assert fake.headers["Authorization"] == "Bearer vapi-test-key-value"


def test_vapi_timeout(tmp_path):
    settings = make_settings(
        tmp_path,
        vapi_api_key="vapi-test-key-value",
        vapi_assistant_id="assistant-1",
        vapi_phone_number_id="phone-1",
    )

    class FakeClient:
        def post(self, url, json, headers, timeout):
            raise httpx.TimeoutException("timed out")

    provider = VapiVoiceProvider(settings, client=FakeClient())
    with pytest.raises(ProviderTimeoutError):
        provider.create_outbound_call(
            OutboundCallRequest(
                internal_call_id="internal-1",
                campaign_id="camp-1",
                technician_id="tech-1",
                technician_name="Avery",
                phone_number="+15555550101",
                company_name="Northline",
                job_description="a visit",
                proposed_date="2026-10-27",
                proposed_time_window="08:00-17:00",
                preferred_language="en",
            )
        )


def test_private_dashboard_reads_accept_the_api_key(tmp_path, sheets):
    application = create_app(
        make_settings(tmp_path, dashboard_public_reads=False),
        sheets=sheets,
        voice=DemoVoiceProvider(),
        clock=FrozenClock(datetime(2026, 10, 22, 15, 0, tzinfo=UTC)),
    )
    with TestClient(application) as private:
        denied = private.get("/api/dashboard")
        allowed = private.get("/api/dashboard", headers={"X-API-Key": "test-api-key-value"})
    assert denied.status_code == 401
    assert allowed.status_code == 200
