import json

from fastapi.testclient import TestClient

from app.main import create_app
from app.services.sheets.memory import MemorySheetsService
from app.services.voice.demo import DemoVoiceProvider
from tests.conftest import make_settings

KEY = {"X-API-Key": "test-api-key-value"}
ACCOUNT = {
    "type": "service_account",
    "client_email": "sheets@example.iam.gserviceaccount.com",
    "private_key": "-----BEGIN PRIVATE KEY-----\nMIIBtest\n-----END PRIVATE KEY-----\n",
}


def _client(tmp_path):
    application = create_app(
        make_settings(tmp_path),
        sheets=MemorySheetsService(),
        voice=DemoVoiceProvider(),
        env_path=tmp_path / "app.env",
        secrets_dir=tmp_path / "secrets",
    )
    return TestClient(application)


def test_settings_round_trip_hides_secrets(tmp_path):
    env = tmp_path / "app.env"
    env.write_text("DATABASE_URL=sqlite:///./keep.db\n# keep this comment\n", encoding="utf-8")
    with _client(tmp_path) as client:
        denied = client.get("/api/settings")
        saved = client.put(
            "/api/settings",
            headers=KEY,
            json={
                "vapi_api_key": "vapi-live-key-value",
                "vapi_assistant_id": "assistant-1",
                "vapi_phone_number_id": "phone-1",
                "vapi_webhook_secret": "webhook-live-secret",
                "authorized_test_numbers": "(555) 555-0199",
                "google_spreadsheet_id": "sheet-123",
                "google_service_account_json": json.dumps(ACCOUNT),
                "demo_mode": True,
            },
        )
        body = saved.json()
        again = client.get("/api/settings", headers=KEY)
    assert denied.status_code == 401
    assert saved.status_code == 200
    assert body["vapi_api_key_hint"] == "••••alue"
    assert "vapi-live-key-value" not in saved.text
    assert "MIIBtest" not in saved.text
    assert "BEGIN PRIVATE KEY" not in saved.text
    assert body["google_service_account_email"] == "sheets@example.iam.gserviceaccount.com"
    assert body["authorized_test_numbers"] == "+15555550199"
    assert body["voice_provider"] == "demo"
    assert body["sheets_backend"] == "memory"
    assert again.json()["vapi_assistant_id"] == "assistant-1"
    text = env.read_text(encoding="utf-8")
    assert "DATABASE_URL=sqlite:///./keep.db" in text
    assert "# keep this comment" in text
    assert "VAPI_API_KEY=vapi-live-key-value" in text
    stored = json.loads((tmp_path / "secrets" / "google-service-account.json").read_text(encoding="utf-8"))
    assert stored["private_key"].startswith("-----BEGIN PRIVATE KEY-----")


def test_blank_secret_keeps_the_saved_value(tmp_path):
    with _client(tmp_path) as client:
        client.put("/api/settings", headers=KEY, json={"vapi_api_key": "vapi-live-key-value"})
        kept = client.put("/api/settings", headers=KEY, json={"vapi_api_key": ""})
    assert kept.status_code == 200
    assert kept.json()["vapi_api_key_hint"] == "••••alue"


def test_invalid_number_and_short_key_are_rejected(tmp_path):
    with _client(tmp_path) as client:
        number = client.put("/api/settings", headers=KEY, json={"authorized_test_numbers": "123"})
        short = client.put("/api/settings", headers=KEY, json={"api_key": "too-short"})
    assert number.status_code == 422
    assert short.status_code == 422
    assert not (tmp_path / "app.env").exists()


def test_live_switch_uses_vapi_without_dialing(tmp_path):
    with _client(tmp_path) as client:
        saved = client.put(
            "/api/settings",
            headers=KEY,
            json={
                "demo_mode": False,
                "allow_real_calls": True,
                "vapi_api_key": "vapi-live-key-value",
                "vapi_assistant_id": "assistant-1",
                "vapi_phone_number_id": "phone-1",
                "vapi_webhook_secret": "webhook-live-secret",
                "authorized_test_numbers": "+15555550199",
            },
        )
        health = client.get("/health")
    assert saved.status_code == 200
    assert saved.json()["voice_provider"] == "vapi"
    assert health.json()["real_calls_armed"] is True
    assert health.json()["demo_mode"] is False
