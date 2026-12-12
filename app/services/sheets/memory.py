"""In-memory spreadsheet used by demo mode and tests."""

from __future__ import annotations

from threading import Lock

from app.core.errors import SheetsError, SheetsRowNotFound, SheetsSchemaError
from app.services.sheets.table import (
    SHEET_HEADERS,
    index_rows,
    merge_row,
    missing_result_columns,
    row_to_record,
    validate_headers,
)


class MemorySheetsService:
    def __init__(self) -> None:
        self._lock = Lock()
        self.headers: list[str] = list(SHEET_HEADERS)
        self.rows: list[list[str]] = []
        self.fail_writes = 0
        self.write_count = 0

    backend_name = "memory"

    def ensure_headers(self) -> None:
        with self._lock:
            if not self.headers:
                self.headers = list(SHEET_HEADERS)
            normalized = validate_headers(self.headers)
            for column in SHEET_HEADERS:
                if column not in normalized:
                    normalized.append(column)
            self.headers = normalized

    def read_technicians(self) -> list[dict[str, str]]:
        with self._lock:
            headers = validate_headers(self.headers)
            index_rows(headers, self.rows)
            return [row_to_record(headers, row) for row in self.rows if any(cell.strip() for cell in row)]

    def upsert_result(self, technician_id: str, fields: dict[str, str]) -> None:
        with self._lock:
            self.write_count += 1
            if self.fail_writes > 0:
                self.fail_writes -= 1
                raise SheetsError("Simulated spreadsheet outage. The result remains saved locally.")
            headers = validate_headers(self.headers)
            missing = missing_result_columns(headers)
            if missing:
                raise SheetsSchemaError(
                    "The spreadsheet is missing result columns: " + ", ".join(missing),
                    details={"missing_columns": missing},
                )
            found = index_rows(headers, self.rows)
            if technician_id not in found:
                raise SheetsRowNotFound(
                    f"No spreadsheet row exists for technician_id {technician_id}. "
                    "Add the technician to the sheet, then retry synchronization."
                )
            index = found[technician_id]
            self.rows[index] = merge_row(headers, self.rows[index], fields)

    def seed_contacts(self, records: list[dict[str, str]]) -> None:
        with self._lock:
            self.headers = list(SHEET_HEADERS)
            self.rows = []
            for record in records:
                self.rows.append([record.get(column, "") for column in self.headers])

    def snapshot(self) -> list[dict[str, str]]:
        with self._lock:
            return [row_to_record(self.headers, row) for row in self.rows]
