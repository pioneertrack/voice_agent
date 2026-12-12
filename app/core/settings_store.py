"""Persist operator credentials in the local .env file and apply them in memory.

Secret values are written to disk and kept on the process settings object.
API responses expose only a short hint, never the full secret.
"""

from __future__ import annotations

import json
from pathlib import Path

from pydantic import BaseModel, Field

from app.core.config import Settings
from app.core.errors import ValidationFailure
from app.core.phones import PhoneNumberError, normalize_phone
from app.services.extraction.dates import normalize_window

SECRET_FIELDS = ("api_key", "vapi_api_key", "vapi_webhook_secret")

ENV_FIELDS: dict[str, str] = {
    "api_key": "API_KEY",
    "demo_mode": "DEMO_MODE",
    "allow_real_calls": "ALLOW_REAL_CALLS",
    "authorized_test_numbers": "AUTHORIZED_TEST_NUMBERS",
    "display_timezone": "DISPLAY_TIMEZONE",
    "company_name": "COMPANY_NAME",
    "job_description": "JOB_DESCRIPTION",
    "proposed_time_window": "PROPOSED_TIME_WINDOW",
    "vapi_api_key": "VAPI_API_KEY",
    "vapi_assistant_id": "VAPI_ASSISTANT_ID",
    "vapi_phone_number_id": "VAPI_PHONE_NUMBER_ID",
    "vapi_base_url": "VAPI_BASE_URL",
    "vapi_webhook_secret": "VAPI_WEBHOOK_SECRET",
    "vapi_use_transient_assistant": "VAPI_USE_TRANSIENT_ASSISTANT",
    "vapi_server_url": "VAPI_SERVER_URL",
    "google_service_account_file": "GOOGLE_SERVICE_ACCOUNT_FILE",
    "google_spreadsheet_id": "GOOGLE_SPREADSHEET_ID",
    "google_sheet_name": "GOOGLE_SHEET_NAME",
}


class SettingsUpdate(BaseModel):
    api_key: str | None = None
    demo_mode: bool | None = None
    allow_real_calls: bool | None = None
    authorized_test_numbers: str | None = None
    display_timezone: str | None = None
    company_name: str | None = None
    job_description: str | None = None
    proposed_time_window: str | None = None
    vapi_api_key: str | None = None
    vapi_assistant_id: str | None = None
    vapi_phone_number_id: str | None = None
    vapi_webhook_secret: str | None = None
    vapi_base_url: str | None = None
    vapi_server_url: str | None = None
    vapi_use_transient_assistant: bool | None = None
    google_spreadsheet_id: str | None = None
    google_sheet_name: str | None = None
    google_service_account_json: str | None = Field(default=None, max_length=100_000)
    clear_google_service_account: bool = False


def secret_hint(value: str) -> str:
    if not value:
        return ""
    if len(value) <= 4:
        return "saved"
    return "••••" + value[-4:]


def service_account_email(path: str) -> str:
    if not path:
        return ""
    file = Path(path)
    if not file.is_file():
        return ""
    try:
        payload = json.loads(file.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return ""
    email = payload.get("client_email") if isinstance(payload, dict) else ""
    return email if isinstance(email, str) else ""


def public_settings(settings: Settings, *, sheets_backend: str, voice_name: str) -> dict:
    return {
        "demo_mode": settings.demo_mode,
        "allow_real_calls": settings.allow_real_calls,
        "authorized_test_numbers": settings.authorized_test_numbers,
        "display_timezone": settings.display_timezone,
        "company_name": settings.company_name,
        "job_description": settings.job_description,
        "proposed_time_window": settings.proposed_time_window,
        "api_key_configured": bool(settings.api_key),
        "api_key_hint": secret_hint(settings.api_key),
        "vapi_api_key_configured": bool(settings.vapi_api_key),
        "vapi_api_key_hint": secret_hint(settings.vapi_api_key),
        "vapi_assistant_id": settings.vapi_assistant_id,
        "vapi_phone_number_id": settings.vapi_phone_number_id,
        "vapi_webhook_secret_configured": bool(settings.vapi_webhook_secret),
        "vapi_webhook_secret_hint": secret_hint(settings.vapi_webhook_secret),
        "vapi_base_url": settings.vapi_base_url,
        "vapi_server_url": settings.vapi_server_url,
        "vapi_use_transient_assistant": settings.vapi_use_transient_assistant,
        "google_spreadsheet_id": settings.google_spreadsheet_id,
        "google_sheet_name": settings.google_sheet_name,
        "google_service_account_configured": bool(settings.google_service_account_file),
        "google_service_account_email": service_account_email(settings.google_service_account_file),
        "sheets_backend": sheets_backend,
        "voice_provider": voice_name,
        "problems": settings.configuration_problems(),
    }


def build_settings(current: Settings, patch: SettingsUpdate, *, secrets_dir: Path) -> Settings:
    incoming = patch.model_dump(exclude_unset=True)
    incoming.pop("google_service_account_json", None)
    clear_account = bool(incoming.pop("clear_google_service_account", False))
    data = current.model_dump()
    for key, value in incoming.items():
        if key in SECRET_FIELDS and not str(value or "").strip():
            continue
        data[key] = value
    if patch.api_key is not None and patch.api_key.strip() and len(patch.api_key.strip()) < 16:
        raise ValidationFailure("The operator key must be at least 16 characters.")
    if patch.api_key and len(patch.api_key.strip()) >= 16:
        data["api_key"] = patch.api_key.strip()
    if patch.google_sheet_name is not None and not patch.google_sheet_name.strip():
        raise ValidationFailure("The sheet tab name cannot be empty.")
    if patch.company_name is not None and not patch.company_name.strip():
        raise ValidationFailure("Company name cannot be empty.")
    if patch.display_timezone is not None:
        _require_timezone(patch.display_timezone)
    if patch.proposed_time_window is not None:
        window = normalize_window(patch.proposed_time_window)
        if window is None:
            raise ValidationFailure("Time window must look like 08:00-17:00, or morning, afternoon, or evening.")
        data["proposed_time_window"] = window
    if patch.authorized_test_numbers is not None:
        data["authorized_test_numbers"] = _normalize_numbers(patch.authorized_test_numbers)
    raw_json = (patch.google_service_account_json or "").strip()
    if raw_json:
        data["google_service_account_file"] = _store_service_account(raw_json, secrets_dir)
    elif clear_account:
        _delete_managed_account(data.get("google_service_account_file", ""), secrets_dir)
        data["google_service_account_file"] = ""
    updated = Settings(**data)
    if updated.authorized_test_numbers.strip():
        try:
            updated.authorized_numbers()
        except PhoneNumberError as exc:
            raise ValidationFailure(str(exc)) from exc
    return updated


def write_env(path: Path, settings: Settings) -> None:
    mapping = _env_mapping(settings)
    lines = path.read_text(encoding="utf-8").splitlines() if path.is_file() else []
    seen: set[str] = set()
    rewritten: list[str] = []
    for line in lines:
        stripped = line.strip()
        if not stripped or stripped.startswith("#") or "=" not in line:
            rewritten.append(line)
            continue
        key = line.split("=", 1)[0].strip()
        if key in mapping:
            rewritten.append(f"{key}={_format_env_value(mapping[key])}")
            seen.add(key)
        else:
            rewritten.append(line)
    for key, value in mapping.items():
        if key not in seen:
            rewritten.append(f"{key}={_format_env_value(value)}")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(rewritten) + "\n", encoding="utf-8")


def refresh_secret_cache(cache: list[str], settings: Settings) -> None:
    cache.clear()
    for value in (settings.api_key, settings.vapi_api_key, settings.vapi_webhook_secret):
        if value and len(value) >= 4 and value not in cache:
            cache.append(value)


def _env_mapping(settings: Settings) -> dict[str, str]:
    values: dict[str, str] = {}
    dumped = settings.model_dump()
    for field, env_name in ENV_FIELDS.items():
        raw = dumped[field]
        if isinstance(raw, bool):
            values[env_name] = "true" if raw else "false"
        else:
            values[env_name] = "" if raw is None else str(raw)
    return values


def _format_env_value(value: str) -> str:
    if any(character in value for character in "\"'#\n") or value.strip() != value:
        escaped = value.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n")
        return f'"{escaped}"'
    return value


def _require_timezone(name: str) -> None:
    try:
        from zoneinfo import ZoneInfo

        ZoneInfo(name)
    except Exception as exc:
        raise ValidationFailure(f"DISPLAY_TIMEZONE is not a valid timezone: {name}") from exc


def _normalize_numbers(value: str) -> str:
    numbers: list[str] = []
    for part in value.split(","):
        text = part.strip()
        if not text:
            continue
        try:
            number = normalize_phone(text)
        except PhoneNumberError as exc:
            raise ValidationFailure(str(exc)) from exc
        if number not in numbers:
            numbers.append(number)
    return ",".join(numbers)


def _store_service_account(raw: str, secrets_dir: Path) -> str:
    try:
        payload = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise ValidationFailure(
            "The service-account value must be the JSON file downloaded from Google Cloud."
        ) from exc
    if not isinstance(payload, dict) or payload.get("type") != "service_account":
        raise ValidationFailure("The JSON must be a Google service-account key (type service_account).")
    email = payload.get("client_email")
    private_key = payload.get("private_key")
    key_ok = isinstance(private_key, str) and "PRIVATE KEY" in private_key
    if not isinstance(email, str) or "@" not in email or not key_ok:
        raise ValidationFailure("The service-account JSON is missing client_email or private_key.")
    secrets_dir.mkdir(parents=True, exist_ok=True)
    target = secrets_dir / "google-service-account.json"
    target.write_text(json.dumps(payload), encoding="utf-8")
    return target.resolve().as_posix()


def _delete_managed_account(current_path: str, secrets_dir: Path) -> None:
    if not current_path:
        return
    file = Path(current_path)
    try:
        if file.is_file() and file.resolve().parent == secrets_dir.resolve():
            file.unlink()
    except OSError:
        return
