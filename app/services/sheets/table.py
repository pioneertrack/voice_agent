"""Shared spreadsheet columns and row merge rules.

Rows are identified by ``technician_id``. Updates replace only the result
columns that this application owns, so a contact-cell edit in the sheet is
not wiped by a call result.
"""

from __future__ import annotations

from app.core.errors import DuplicateSheetRow, SheetsSchemaError

SHEET_HEADERS = [
    "technician_id",
    "name",
    "phone_number",
    "email",
    "preferred_language",
    "availability_status",
    "available_date",
    "available_time_window",
    "job_acceptance",
    "call_status",
    "call_attempt_count",
    "last_call_at",
    "next_follow_up_at",
    "call_summary",
    "manual_review_required",
    "last_error",
    "updated_at",
]

REQUIRED_CONTACT_COLUMNS = ("technician_id", "name", "phone_number")
RESULT_COLUMNS = (
    "availability_status",
    "available_date",
    "available_time_window",
    "job_acceptance",
    "call_status",
    "call_attempt_count",
    "last_call_at",
    "next_follow_up_at",
    "call_summary",
    "manual_review_required",
    "last_error",
    "updated_at",
)


def normalize_header(value: str) -> str:
    return value.strip().lower().replace(" ", "_")


def validate_headers(headers: list[str]) -> list[str]:
    normalized = [normalize_header(item) for item in headers if normalize_header(item)]
    missing = [name for name in REQUIRED_CONTACT_COLUMNS if name not in normalized]
    if missing:
        raise SheetsSchemaError(
            "The spreadsheet is missing required columns: " + ", ".join(missing) + ". "
            "Run scripts/init_spreadsheet.py or copy templates/technicians_template.csv.",
            details={"missing_columns": missing},
        )
    return normalized


def missing_result_columns(headers: list[str]) -> list[str]:
    return [name for name in RESULT_COLUMNS if name not in headers]


def index_rows(headers: list[str], rows: list[list[str]]) -> dict[str, int]:
    """Map technician_id to a 0-based data-row index. Header is not included."""
    if "technician_id" not in headers:
        raise SheetsSchemaError("technician_id column is required.")
    position = headers.index("technician_id")
    found: dict[str, int] = {}
    for offset, row in enumerate(rows):
        if position >= len(row):
            continue
        technician_id = row[position].strip()
        if not technician_id:
            continue
        if technician_id in found:
            raise DuplicateSheetRow(
                f"technician_id {technician_id} appears more than once. Remove the duplicate before writing results."
            )
        found[technician_id] = offset
    return found


def row_to_record(headers: list[str], row: list[str]) -> dict[str, str]:
    record: dict[str, str] = {}
    for index, header in enumerate(headers):
        record[header] = row[index].strip() if index < len(row) and row[index] is not None else ""
    return record


def merge_row(headers: list[str], existing: list[str], updates: dict[str, str]) -> list[str]:
    width = len(headers)
    row = ["" if cell is None else str(cell) for cell in existing]
    if len(row) < width:
        row.extend([""] * (width - len(row)))
    row = row[:width]
    for key, value in updates.items():
        if key not in headers:
            continue
        row[headers.index(key)] = "" if value is None else str(value)
    return row
