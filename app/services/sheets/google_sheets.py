"""Google Sheets read and write path.

Rows are matched on technician_id. Result writes merge into the existing row
so contact cells are preserved. A missing id is reported and is not appended,
which avoids duplicate technicians when a sync is retried.
"""

from __future__ import annotations

import time
from threading import Lock
from typing import Any

from app.core.config import Settings
from app.core.errors import SheetsConfigError, SheetsError, SheetsRowNotFound, SheetsSchemaError
from app.core.logging import get_logger
from app.services.sheets.table import (
    SHEET_HEADERS,
    index_rows,
    merge_row,
    missing_result_columns,
    row_to_record,
    validate_headers,
)

logger = get_logger(__name__)
_SCOPES = ["https://www.googleapis.com/auth/spreadsheets"]
_RETRYABLE = {429, 500, 502, 503}


class GoogleSheetsService:
    backend_name = "google"

    def __init__(
        self,
        settings: Settings,
        api: Any | None = None,
        sleeper=time.sleep,
    ) -> None:
        self._settings = settings
        self._api = api
        self._sleeper = sleeper
        self._lock = Lock()
        self._service = None

    def ensure_headers(self) -> None:
        with self._lock:
            values = self._read_values()
            headers = [str(cell) for cell in values[0]] if values else []
            if not headers:
                self._write_row(1, list(SHEET_HEADERS))
                return
            normalized = validate_headers(headers)
            changed = False
            for column in SHEET_HEADERS:
                if column not in normalized:
                    normalized.append(column)
                    changed = True
            if changed or [item.strip().lower().replace(" ", "_") for item in headers] != normalized:
                self._write_row(1, normalized)

    def read_technicians(self) -> list[dict[str, str]]:
        with self._lock:
            values = self._read_values()
            if not values:
                raise SheetsSchemaError(
                    "The spreadsheet tab is empty. Run scripts/init_spreadsheet.py to write the header row."
                )
            headers = validate_headers([str(cell) for cell in values[0]])
            data = [[str(cell) for cell in row] for row in values[1:]]
            index_rows(headers, data)
            return [row_to_record(headers, row) for row in data if any(str(cell).strip() for cell in row)]

    def upsert_result(self, technician_id: str, fields: dict[str, str]) -> None:
        with self._lock:
            values = self._read_values()
            if not values:
                raise SheetsSchemaError("The spreadsheet tab is empty.")
            headers = validate_headers([str(cell) for cell in values[0]])
            missing = missing_result_columns(headers)
            if missing:
                raise SheetsSchemaError(
                    "The spreadsheet is missing result columns: " + ", ".join(missing) + ". "
                    "Run scripts/init_spreadsheet.py to add them without removing existing columns.",
                    details={"missing_columns": missing},
                )
            data = [["" if cell is None else str(cell) for cell in row] for row in values[1:]]
            found = index_rows(headers, data)
            if technician_id not in found:
                raise SheetsRowNotFound(
                    f"No spreadsheet row exists for technician_id {technician_id}. "
                    "Add that technician to the sheet, then retry synchronization."
                )
            index = found[technician_id]
            merged = merge_row(headers, data[index], fields)
            self._write_row(index + 2, merged)

    def snapshot(self) -> list[dict[str, str]]:
        return self.read_technicians()

    def _sheet_range(self, a1: str) -> str:
        name = self._settings.google_sheet_name.replace("'", "''")
        return f"'{name}'!{a1}"

    def _read_values(self) -> list[list]:
        body = self._execute(
            lambda: (
                self._client()
                .spreadsheets()
                .values()
                .get(
                    spreadsheetId=self._settings.google_spreadsheet_id,
                    range=self._sheet_range("A1:Z"),
                )
            )
        )
        return body.get("values", [])

    def _write_row(self, row_number: int, row: list[str]) -> None:
        self._execute(
            lambda: (
                self._client()
                .spreadsheets()
                .values()
                .update(
                    spreadsheetId=self._settings.google_spreadsheet_id,
                    range=self._sheet_range(f"A{row_number}"),
                    valueInputOption="RAW",
                    body={"values": [row]},
                )
            )
        )

    def _execute(self, factory):
        delay = 0.5
        attempts = max(1, self._settings.sheets_max_retries)
        last_error: Exception | None = None
        for attempt in range(attempts):
            try:
                return factory().execute()
            except Exception as exc:
                last_error = exc
                status = _status_code(exc)
                retryable = status in _RETRYABLE or _is_timeout(exc)
                if not retryable or attempt == attempts - 1:
                    raise SheetsError(_public_sheet_error(exc)) from exc
                logger.warning("sheets request retry attempt=%s status=%s", attempt + 1, status)
                self._sleeper(delay)
                delay = min(8.0, delay * 2)
        raise SheetsError(_public_sheet_error(last_error))

    def _client(self):
        if self._api is not None:
            return self._api
        if self._service is None:
            self._service = _build(self._settings)
        return self._service


class UnconfiguredSheets:
    backend_name = "unconfigured"

    def ensure_headers(self) -> None:
        raise SheetsConfigError(
            "Google Sheets is not configured. Set GOOGLE_SERVICE_ACCOUNT_FILE and GOOGLE_SPREADSHEET_ID."
        )

    def read_technicians(self) -> list[dict[str, str]]:
        raise SheetsConfigError(
            "Google Sheets is not configured. Set GOOGLE_SERVICE_ACCOUNT_FILE and GOOGLE_SPREADSHEET_ID."
        )

    def upsert_result(self, technician_id: str, fields: dict[str, str]) -> None:
        raise SheetsConfigError("Google Sheets is not configured, so this result was kept in the local database only.")

    def snapshot(self) -> list[dict[str, str]]:
        return []


def _build(settings: Settings):
    try:
        import httplib2
        from google.oauth2 import service_account
        from google_auth_httplib2 import AuthorizedHttp
        from googleapiclient.discovery import build
    except ImportError as exc:
        raise SheetsConfigError("Google API libraries are not installed.") from exc
    credentials = service_account.Credentials.from_service_account_file(
        settings.google_service_account_file,
        scopes=_SCOPES,
    )
    authed = AuthorizedHttp(credentials, http=httplib2.Http(timeout=settings.sheets_timeout_seconds))
    return build("sheets", "v4", http=authed, cache_discovery=False)


def _status_code(exc: Exception) -> int:
    response = getattr(exc, "resp", None)
    status = getattr(response, "status", None)
    if isinstance(status, int):
        return status
    return 0


def _is_timeout(exc: Exception) -> bool:
    if isinstance(exc, TimeoutError):
        return True
    name = exc.__class__.__name__.lower()
    return "timeout" in name


def _public_sheet_error(exc: Exception | None) -> str:
    if exc is None:
        return "Google Sheets request failed."
    text = str(exc)
    if "private_key" in text or "BEGIN PRIVATE KEY" in text:
        text = "Google Sheets rejected the service-account credentials."
    if len(text) > 300:
        text = text[:300]
    return f"Google Sheets request failed: {text}"
