"""Write the header row, and optionally fictional demo contacts, to Google Sheets."""

from __future__ import annotations

import argparse
import csv
from pathlib import Path

from app.core.config import get_settings
from app.services.sheets.google_sheets import GoogleSheetsService
from app.services.sheets.table import SHEET_HEADERS


def main() -> None:
    parser = argparse.ArgumentParser(description="Initialize the technician spreadsheet.")
    parser.add_argument(
        "--demo-rows",
        action="store_true",
        help="Add the fictional 555-0100 contacts when the data area is empty.",
    )
    args = parser.parse_args()
    settings = get_settings()
    if not settings.sheets_configured:
        raise SystemExit("Set GOOGLE_SERVICE_ACCOUNT_FILE and GOOGLE_SPREADSHEET_ID before running this script.")
    service = GoogleSheetsService(settings)
    service.ensure_headers()
    if not args.demo_rows:
        print(f"Header row is ready on tab {settings.google_sheet_name}.")
        return
    existing = service.read_technicians()
    if existing:
        print("The sheet already has technician rows. Demo rows were not added.")
        return
    path = Path(__file__).resolve().parents[1] / "templates" / "technicians_demo.csv"
    with path.open(newline="", encoding="utf-8") as handle:
        rows = list(csv.DictReader(handle))
    # Seed through the values API by upserting after inserting contact rows.
    client = service._client()
    name = settings.google_sheet_name.replace("'", "''")
    values = [[row.get(column, "") for column in SHEET_HEADERS] for row in rows]
    client.spreadsheets().values().update(
        spreadsheetId=settings.google_spreadsheet_id,
        range=f"'{name}'!A2",
        valueInputOption="RAW",
        body={"values": values},
    ).execute()
    print(f"Wrote {len(values)} fictional technicians. These numbers are not for live dialing.")


if __name__ == "__main__":
    main()
