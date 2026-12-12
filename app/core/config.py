"""Typed environment configuration.

Secrets are read from the environment or a local ``.env`` file. They are never
given real defaults and are never written to the dashboard.
"""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from app.core.phones import PhoneNumberError, normalize_phone


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    app_env: str = "development"
    app_name: str = "Technician Outreach"
    log_level: str = "INFO"
    database_url: str = "sqlite:///./data/outreach.db"
    api_key: str = Field(default="")

    demo_mode: bool = True
    allow_real_calls: bool = False
    authorized_test_numbers: str = ""
    display_timezone: str = "America/New_York"
    dashboard_public_reads: bool = True
    rate_limit_per_minute: int = 120

    company_name: str = "Northline Field Services"
    job_description: str = "a residential HVAC service visit"
    proposed_time_window: str = "08:00-17:00"
    preferred_language_default: str = "en"

    vapi_api_key: str = ""
    vapi_assistant_id: str = ""
    vapi_phone_number_id: str = ""
    vapi_base_url: str = "https://api.vapi.ai"
    vapi_webhook_secret: str = ""
    vapi_timeout_seconds: float = 20.0
    vapi_use_transient_assistant: bool = False
    vapi_server_url: str = ""

    google_service_account_file: str = ""
    google_spreadsheet_id: str = ""
    google_sheet_name: str = "Technicians"
    sheets_timeout_seconds: float = 20.0
    sheets_max_retries: int = 3

    max_call_attempts: int = 3
    retry_cooldown_seconds: int = 300
    retry_cooldown_cap_seconds: int = 3600
    campaign_concurrency: int = 2
    max_technicians_per_campaign: int = 25
    demo_auto_complete: bool = True

    transcript_retention_hours: int = 72
    transcript_excerpt_max_chars: int = 400
    retain_transcripts: bool = False

    @field_validator("vapi_base_url")
    @classmethod
    def _strip_base(cls, value: str) -> str:
        return value.rstrip("/")

    @property
    def sheets_configured(self) -> bool:
        return bool(self.google_service_account_file and self.google_spreadsheet_id)

    @property
    def vapi_configured(self) -> bool:
        return bool(self.vapi_api_key and self.vapi_assistant_id and self.vapi_phone_number_id)

    def authorized_numbers(self) -> set[str]:
        numbers: set[str] = set()
        for part in self.authorized_test_numbers.split(","):
            text = part.strip()
            if not text:
                continue
            numbers.add(normalize_phone(text))
        return numbers

    def configuration_problems(self) -> list[str]:
        """Problems that degrade health. Demo mode can still boot."""
        problems: list[str] = []
        if not self.api_key or len(self.api_key) < 16:
            problems.append("API_KEY must be set to a random string of at least 16 characters.")
        if self.display_timezone:
            try:
                from zoneinfo import ZoneInfo

                ZoneInfo(self.display_timezone)
            except Exception:
                problems.append(f"DISPLAY_TIMEZONE is not a valid timezone: {self.display_timezone}")
        if self.authorized_test_numbers.strip():
            try:
                self.authorized_numbers()
            except PhoneNumberError as exc:
                problems.append(f"AUTHORIZED_TEST_NUMBERS is invalid: {exc}")
        if self.allow_real_calls and self.demo_mode:
            problems.append(
                "ALLOW_REAL_CALLS is set, but DEMO_MODE is on. Real calls stay disabled until DEMO_MODE is false."
            )
        if not self.demo_mode and self.allow_real_calls:
            if not self.vapi_configured:
                problems.append("Real calls need VAPI_API_KEY, VAPI_ASSISTANT_ID, and VAPI_PHONE_NUMBER_ID.")
            if not self.vapi_webhook_secret:
                problems.append("Real calls need VAPI_WEBHOOK_SECRET so webhooks can be authenticated.")
            if self.vapi_use_transient_assistant and not self.vapi_server_url:
                problems.append(
                    "VAPI_USE_TRANSIENT_ASSISTANT requires VAPI_SERVER_URL "
                    "(the public https URL of POST /webhooks/vapi)."
                )
            try:
                if not self.authorized_numbers():
                    problems.append(
                        "Real calls need AUTHORIZED_TEST_NUMBERS. This proof of concept will not dial any other number."
                    )
            except PhoneNumberError:
                pass
        if not self.demo_mode and not self.sheets_configured:
            problems.append(
                "Google Sheets is not configured. Results will remain in SQLite "
                "until GOOGLE_SERVICE_ACCOUNT_FILE and GOOGLE_SPREADSHEET_ID are set."
            )
        if self.sheets_configured:
            path = Path(self.google_service_account_file)
            if not path.is_file():
                problems.append(f"GOOGLE_SERVICE_ACCOUNT_FILE does not exist: {self.google_service_account_file}")
        if self.retain_transcripts:
            problems.append(
                "RETAIN_TRANSCRIPTS is set, but this proof of concept stores only short "
                "excerpts and discards them after TRANSCRIPT_RETENTION_HOURS."
            )
        return problems

    def real_call_blockers(self, *, confirm: bool) -> list[str]:
        blockers: list[str] = []
        if self.demo_mode:
            blockers.append("DEMO_MODE is on. Real phone calls are disabled.")
        if not self.allow_real_calls:
            blockers.append("ALLOW_REAL_CALLS is false. Set it to true only for an authorized test.")
        if not confirm:
            blockers.append("Starting a live campaign requires confirm_real_calls=true on the request.")
        if not self.vapi_configured:
            blockers.append("Vapi credentials are incomplete.")
        if not self.vapi_webhook_secret:
            blockers.append("VAPI_WEBHOOK_SECRET is required before a live campaign can start.")
        try:
            if not self.authorized_numbers():
                blockers.append("AUTHORIZED_TEST_NUMBERS is empty.")
        except PhoneNumberError as exc:
            blockers.append(str(exc))
        return blockers


@lru_cache
def get_settings() -> Settings:
    return Settings()
