from datetime import UTC, datetime
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.core.clock import FrozenClock
from app.core.config import Settings
from app.main import create_app
from app.services.sheets.memory import MemorySheetsService
from app.services.voice.demo import DemoVoiceProvider


def make_settings(tmp_path: Path, **overrides) -> Settings:
    values = {
        "api_key": "test-api-key-value",
        "demo_mode": True,
        "allow_real_calls": False,
        "database_url": "sqlite:///" + (tmp_path / "outreach.db").as_posix(),
        "vapi_webhook_secret": "webhook-secret-value",
        "rate_limit_per_minute": 0,
        "dashboard_public_reads": True,
        "transcript_retention_hours": 72,
        "demo_auto_complete": True,
    }
    values.update(overrides)
    return Settings(_env_file=None, **values)


@pytest.fixture
def sheets() -> MemorySheetsService:
    return MemorySheetsService()


@pytest.fixture
def client(tmp_path, sheets):
    application = create_app(
        make_settings(tmp_path),
        sheets=sheets,
        voice=DemoVoiceProvider(),
        clock=FrozenClock(datetime(2026, 10, 22, 15, 0, tzinfo=UTC)),
    )
    with TestClient(application) as test_client:
        test_client.app = application
        yield test_client
