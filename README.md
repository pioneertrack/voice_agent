# Technician outreach and availability

Proof of concept for an outbound voice agent that asks technicians about availability, turns the conversation into a validated result, and writes that result back to the matching Google Sheets row.

The default configuration is a demonstration. It loads five fictional technicians, simulates the calls, and updates an in-memory sheet. It does not dial a phone number on startup, and demonstration mode cannot place a real call.

Day-to-day steps are in [GUIDE.md](GUIDE.md).

Real outbound calling and a live Google spreadsheet were **not** executed while building this repository. The Vapi client and the Sheets client follow the documented APIs and are covered by tests that use fakes. A live call still needs the accounts and confirmation steps below.

## What a completed call does

1. Technician contact rows are read from Google Sheets, or from the built-in fictional list in demonstration mode.
2. An operator creates a campaign for selected technicians and starts it. Starting a campaign is always an explicit request.
3. The voice provider places one outbound call per ready technician, within the campaign concurrency limit.
4. The assistant identifies itself as automated, asks whether now is a good time, and asks about the proposed date and job.
5. The completion webhook is checked for authenticity, stored once, and turned into a structured result.
6. The result is committed to SQLite before any spreadsheet write.
7. The matching technician row is updated by `technician_id`. Contact cells are left in place.
8. If the spreadsheet write fails, the result stays in SQLite with `sheets_sync_status=failed`. `POST /api/sync/sheets` retries it.

Confirmed availability requires a clear acceptance and a date from the technician's own words. "Maybe", a callback request, a contradiction, a past date, or a provider label that disagrees with the transcript is not confirmed. Those results are flagged for review.

## Layout

```
app/api/            HTTP routes and the Vapi webhook
app/core/           Settings, logging, clock, phone numbers, webhook auth
app/models/         SQLAlchemy tables
app/schemas/        Pydantic models and status enums
app/repositories/   Persistence queries
app/services/voice/ Provider interface, Vapi adapter, demo adapter, assistant copy
app/services/sheets/ Google Sheets, in-memory sheet, row merge rules
app/services/outreach/ Campaigns, call states, retries, synchronization
app/services/extraction/ Date parsing and availability rules
app/dashboard/      Server-rendered dashboard
config/             Assistant JSON to paste into Vapi
templates/          Spreadsheet header and fictional contacts
samples/webhooks/   Example completion payload
scripts/            Sheet initialization and assistant export
tests/              Unit and workflow tests; no network calls
```

The dashboard is one HTML page served by FastAPI. A separate React app was not added, so the demonstration runs as a single process.

## Run the demonstration

Requires Python 3.12 or newer.

```powershell
cd D:\voiceagent
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -e ".[dev]"
Copy-Item .env.example .env
```

Set `API_KEY` in `.env` to a random string of at least 16 characters. Leave `DEMO_MODE=true` and `ALLOW_REAL_CALLS=false`.

```powershell
uvicorn app.asgi:app --reload
```

Open [http://127.0.0.1:8000](http://127.0.0.1:8000). The status pill says **Demonstration data**, and the banner says no phone call will be placed. Choose **Run demonstration outreach**. The five fictional technicians are called through the demo provider, which never opens a network connection:

| Technician | Phone (fictional) | Scripted result |
| --- | --- | --- |
| Avery Chen | +1 555-555-0101 | Confirmed for the proposed Tuesday afternoon |
| Blake Ortiz | +1 555-555-0102 | Unavailable |
| Casey Nguyen | +1 555-555-0103 | Callback tomorrow afternoon |
| Drew Patel | +1 555-555-0104 | "Maybe. I'm not sure." Manual review; not confirmed |
| Ellis Brooks | +1 555-555-0105 | Unanswered |

The sheet preview at the bottom of the dashboard is the in-memory stand-in for Google Sheets. Avery's name and phone stay in the contact columns while the result columns update. Drew stays unconfirmed even though the sample provider payload claims `confirmed`.

**Replay webhook** posts the same completion event again. The second delivery is ignored. The sheet write count does not increase.

To inspect one result, including the short evidence excerpt, enter the API key in the dashboard and use the call API:

```powershell
$headers = @{ "X-API-Key" = "your-api-key" }
Invoke-RestMethod http://127.0.0.1:8000/api/dashboard
Invoke-RestMethod http://127.0.0.1:8000/api/calls/CALL_ID -Headers $headers
```

Dashboard reads are public while `DASHBOARD_PUBLIC_READS=true`. Mutations always require `X-API-Key`. Set `DASHBOARD_PUBLIC_READS=false` to require the key for reads as well. The key stays in the browser's `sessionStorage` under `outreach_api_key` and is not written into the page.

## Docker

```powershell
Copy-Item .env.example .env
docker compose up --build
```

The API listens on port 8000. SQLite is stored in `./data`. Mount a service-account JSON at `./secrets` and point `GOOGLE_SERVICE_ACCOUNT_FILE` at the path inside the container, for example `/app/secrets/sheets.json`.

## Tests and static checks

```powershell
python -m pytest
python -m ruff check app tests scripts
python -m ruff format --check app tests scripts
python -m mypy app
```

Tests use a temporary SQLite file, the in-memory sheet, and either the demo provider or a fake HTTP client. They do not call Vapi or Google.

## Configuration

Every secret comes from the environment. `.env.example` lists the names with empty secret values. Copy it to `.env`. Do not commit `.env`, service-account JSON, or API keys.

| Variable | Role |
| --- | --- |
| `API_KEY` | Required for every mutation. Minimum 16 characters. |
| `DEMO_MODE` | Default `true`. Forces simulated campaigns and the demo voice provider. |
| `ALLOW_REAL_CALLS` | Must be `true` before a live campaign can start. Default `false`. |
| `AUTHORIZED_TEST_NUMBERS` | Comma-separated E.164 numbers that a live campaign is allowed to dial. |
| `DATABASE_URL` | Default `sqlite:///./data/outreach.db`. The `data` directory is created on startup. |
| `DISPLAY_TIMEZONE` | Used for spoken dates and the timestamps written to the sheet. Default `America/New_York`. Stored timestamps are UTC. |
| `COMPANY_NAME`, `JOB_DESCRIPTION`, `PROPOSED_TIME_WINDOW` | Spoken by the assistant. The proposed date defaults to the next Tuesday in the display timezone. |
| `VAPI_API_KEY`, `VAPI_ASSISTANT_ID`, `VAPI_PHONE_NUMBER_ID` | Required together for a live call. |
| `VAPI_WEBHOOK_SECRET` | Must match the Bearer credential or `X-Vapi-Secret` configured on the assistant. |
| `VAPI_USE_TRANSIENT_ASSISTANT` | Default `false`. See the Vapi section before turning this on. |
| `GOOGLE_SERVICE_ACCOUNT_FILE`, `GOOGLE_SPREADSHEET_ID`, `GOOGLE_SHEET_NAME` | Required together for a live sheet. |
| `MAX_CALL_ATTEMPTS` | Includes the first attempt. Default 3. |
| `RETRY_COOLDOWN_SECONDS`, `RETRY_COOLDOWN_CAP_SECONDS` | Delay is `min(cap, base * 2^(attempt-1))`. Default base 300 seconds, cap 3600. |
| `CAMPAIGN_CONCURRENCY` | How many calls in one campaign may be in flight. Default 2. |
| `TRANSCRIPT_RETENTION_HOURS` | Evidence excerpts are cleared after this many hours. Default 72. `0` keeps them. |
| `TRANSCRIPT_EXCERPT_MAX_CHARS` | Default 400. Full transcripts are never stored. |
| `RETAIN_TRANSCRIPTS` | Kept for the health check. `true` is reported as a warning; it does not enable full transcript storage. |
| `RATE_LIMIT_PER_MINUTE` | In-memory limit for `/api` routes, per client address. `0` disables it. |
| `DASHBOARD_PUBLIC_READS` | Default `true`. |

`GET /health` reports configuration problems. A missing Vapi key is a problem only when real calls are armed. The process still starts so the demonstration can run.

## Google Sheets

The sheet is the contact list and the place results are published. SQLite is the record of campaigns, calls, webhook deliveries, and extracted results.

Required contact columns: `technician_id`, `name`, `phone_number`. Optional columns are listed in `templates/technicians_template.csv`. Missing result columns are added by the setup script without reordering existing columns. Rows are matched on `technician_id`. A result for an unknown id is an error. The application does not append a new technician row, so a bad id cannot create a duplicate.

1. Create a spreadsheet and a tab named `Technicians`, or another name you set as `GOOGLE_SHEET_NAME`.
2. In Google Cloud, create a project, enable the Google Sheets API, and create a service account.
3. Download the JSON key and store it outside the repository, for example `D:\voiceagent\secrets\sheets.json`. That directory is gitignored.
4. Share the spreadsheet with the service-account email as an editor.
5. Copy the spreadsheet id from the sheet URL into `GOOGLE_SPREADSHEET_ID`.
6. Set `GOOGLE_SERVICE_ACCOUNT_FILE` to the JSON path.

```powershell
python scripts/init_spreadsheet.py
python scripts/init_spreadsheet.py --demo-rows
```

`--demo-rows` writes the fictional 555-0100 contacts only when the data area is empty. Replace them before any live campaign. The live client has not been run against Google in this repository. Writes retry HTTP 429, 500, 502, and 503, and timeouts, with a short exponential delay.

A failed sync leaves `sheets_sync_status=failed` and `last_error` on the technician. `POST /api/sync/sheets` with the API key retries every pending or failed result. Repeating a successful sync writes the same result columns again and does not add a row.

## Vapi

Outbound calls use `POST https://api.vapi.ai/call` with `Authorization: Bearer <VAPI_API_KEY>`. The body sends `assistantId`, `phoneNumberId`, and `customer` (`number`, `name`, `externalId` set to the internal call id). Per-call context goes in `assistantOverrides.variableValues` and `assistantOverrides.metadata`. The metadata carries `internalCallId`, `campaignId`, and `technicianId`.

A free Vapi phone number cannot place outbound calls. Import a number from Twilio, Telnyx, or DIDWW, and use that number's id as `VAPI_PHONE_NUMBER_ID`.

Create the assistant from `config/vapi_assistant.json`:

```powershell
python scripts/print_vapi_assistant.py
```

Then in the Vapi dashboard:

1. Create an assistant and paste the model, first message, tools, and structured-output schema from that JSON. Replace `https://YOUR_PUBLIC_HOST/webhooks/vapi` with a public HTTPS URL that reaches this application.
2. Set the server URL on the **saved assistant**, not only on the create-call request. For organizations created on or after 2026-09-23, a server URL supplied on the API request does not receive the organization's webhook credential. This application therefore does not put `server` in `assistantOverrides`.
3. Set the assistant credential to the same value as `VAPI_WEBHOOK_SECRET`. The webhook accepts `Authorization: Bearer <secret>` or the legacy `X-Vapi-Secret` header. The HMAC payload format is chosen in the Vapi dashboard, so this application does not guess an HMAC scheme.
4. Subscribe the assistant to `status-update` and `end-of-call-report`.
5. Put only an authorized handset in `AUTHORIZED_TEST_NUMBERS`.

`VAPI_USE_TRANSIENT_ASSISTANT=true` builds the assistant on each call and adds `server.headers` with the bearer secret. Prefer the saved assistant. The secret is never written into `config/vapi_assistant.json`.

The assistant's structured output is read from `analysis.structuredData` and from `artifact.structuredOutputs`. Both are treated as untrusted. A model-produced status or summary cannot by itself confirm availability.

### Live test call

Do this only with a number you are allowed to call.

1. Set `DEMO_MODE=false` and `ALLOW_REAL_CALLS=true`.
2. Set the Vapi key, assistant id, phone number id, and webhook secret.
3. Set `AUTHORIZED_TEST_NUMBERS` to the E.164 test handset.
4. Create a campaign with `"simulate": false` and that technician only.
5. Start it with `{"confirm_real_calls": true}`.

```powershell
$body = @{
  name = "Authorized test"
  technician_ids = @("tech-1001")
  simulate = $false
} | ConvertTo-Json
Invoke-RestMethod http://127.0.0.1:8000/api/campaigns -Method Post -Headers $headers -Body $body -ContentType "application/json"
Invoke-RestMethod http://127.0.0.1:8000/api/campaigns/CAMPAIGN_ID/start -Method Post -Headers $headers -Body '{"confirm_real_calls": true}' -ContentType "application/json"
```

Any number that is not on the allowlist is marked failed and is not sent to Vapi. Omitting `confirm_real_calls: true` returns 403 and leaves the campaign in `draft`. Demonstration mode ignores a real provider even if one is configured. Calls are not placed when the process starts.

## Call states and retries

`pending` → `dispatching` → `queued` → `ringing` → `in_progress` → `awaiting_report` → a terminal status.

Terminal statuses: `completed`, `unanswered`, `busy`, `voicemail`, `failed`, `cancelled`. A normal `ended` status waits for the end-of-call report. `customer-did-not-answer`, `customer-busy`, voicemail, and call-start or pipeline errors become terminal immediately. A later report can still refine a no-conversation result when the technician actually spoke.

Outcomes: `confirmed_available`, `tentative`, `unavailable`, `callback_requested`, `unanswered`, `busy`, `voicemail`, `failed`, `needs_review`.

Retries are not automatic. `POST /api/calls/{call_id}/retry` creates the next attempt for `unanswered`, `busy`, `voicemail`, or `failed` after the cooldown, and stops at `max_attempts`. One in-flight call is allowed per phone number. Starting a campaign that is already running returns 409.

Webhook deliveries are idempotent. A `status-update` is keyed by provider call id plus status. An `end-of-call-report` is keyed once per provider call id. A duplicate returns `duplicate: true` and does not change the result. An event for an unknown call returns 200 and is not stored, so a provider retry can succeed after the call row exists.

## API

Errors use `{ "error": { "code", "message" } }`. Validation errors return 422.

| Method | Path | Auth | Success |
| --- | --- | --- | --- |
| GET | `/health` | Public | 200 |
| GET | `/` | Public | Dashboard |
| GET | `/api/dashboard` | Public, or API key if reads are private | 200 |
| GET | `/api/technicians` | API key | 200 |
| POST | `/api/technicians/sync` | API key | 200 |
| POST | `/api/campaigns` | API key | 200, body is the campaign |
| GET | `/api/campaigns` | Public or API key | 200 |
| GET | `/api/campaigns/{id}` | Public or API key | 200, 404 |
| POST | `/api/campaigns/{id}/start` | API key | 200, 403, 409 |
| GET | `/api/calls/{id}` | API key | 200, includes the evidence excerpt |
| POST | `/api/calls/{id}/retry` | API key | 200, 409 |
| POST | `/api/results/{id}/review` | API key | 200 |
| POST | `/api/sync/sheets` | API key | 200 |
| POST | `/api/demo/run` | API key | 200, simulated campaign |
| POST | `/api/demo/replay` | API key, body `{ "call_id" }` | 200 |
| GET | `/api/demo/sheet` | Public or API key | 200 |
| GET | `/api/demo/sample-webhook?call_id=` | API key, simulated calls only | 200 |
| POST | `/webhooks/vapi` | Bearer secret or `X-Vapi-Secret` | 200, 401 |

`POST /api/results/{id}/review` accepts `decision` of `approve` or `correct`. Approving keeps the extracted fields and clears the review flag. Correcting to confirmed availability requires a date that is not in the past. The corrected result is synced to the sheet after it is saved.

`samples/webhooks/end_of_call_confirmed.sample.json` shows the completion shape. Replace the ids with a real simulated call, or use `GET /api/demo/sample-webhook` and `POST /api/demo/replay`. Posting the sample file unchanged does not update a row, because the call id will not match.

## Review from the dashboard

Enter the API key, then **Review** on a technician who needs attention. Approving Drew's ambiguous answer records the human decision without turning it into a confirmation. To correct a result, send `decision: "correct"` with the replacement fields.

## Synchronization and recovery

- Contact import runs at startup when Google Sheets is configured, and whenever `POST /api/technicians/sync` is called. A sheet error is logged and does not block the demonstration.
- In demonstration mode the fictional technicians are seeded into SQLite and the in-memory sheet. Restarting reloads that sheet from SQLite.
- The availability result is committed first. A spreadsheet outage after that commit is visible on the technician row and in the dashboard sync-failure list.
- Result writes replace the result columns this application owns and leave contact columns unchanged. A later call can replace an earlier availability value in the sheet. The earlier result remains in SQLite. A failed write records `last_error` and does not add a row.
- Evidence excerpts are removed after `TRANSCRIPT_RETENTION_HOURS`. The outcome, date, and summary remain.

## Security notes

- Webhook authentication compares the configured secret with `hmac.compare_digest` after hashing both sides.
- Logs redact bearer tokens and configured secrets. Evidence excerpts are not written to the dashboard activity list.
- Phone numbers are stored in E.164 and shown masked in the dashboard. A 10-digit US number gains `+1`.
- The dashboard does not receive the Vapi key, the webhook secret, or the service-account file.
- Automated outbound calls can be regulated. Call only numbers you are authorized to dial, and confirm consent obligations before using this beyond a controlled test.

## Recurring costs

This application has no license fee. Prices below were taken from Vapi's published pricing and the outbound-calling documentation around 21 October 2026. They change. Confirm them on [vapi.ai/pricing](https://vapi.ai/pricing) and with the carrier before a client estimate. No paid call was placed from this repository, so there is no measured bill.

| Service | What is billed | Published basis |
| --- | --- | --- |
| Vapi | Voice-agent hosting | $0.05 per minute, prepaid |
| Speech-to-text, model, and voice | Passed through at the provider's price | Chosen in the assistant. The exported assistant uses OpenAI `gpt-4.1`. A typical stack is additional per-minute cost on top of hosting. |
| Outbound number | Carrier, not Vapi | Free Vapi numbers are inbound only. Twilio, Telnyx, or DIDWW bill the number and the outbound minutes separately. |
| Google Sheets API | Spreadsheet reads and writes | No charge within Google's quota for a normal service-account integration. |
| This application | Local process and SQLite | No separate charge. |

A two-minute test call is on the order of hosting plus model and carrier minutes. It is not a fixed price from this repository.

## Limitations

- Live Vapi dialing and a live Google Sheet were not verified here.
- Availability is decided by deterministic checks on the technician's words and validated dates. There is no confidence score.
- Only Bearer and `X-Vapi-Secret` webhook authentication are implemented.
- The rate limit is per process and resets when the process restarts.
- A month-and-day that has already passed rolls forward one year. An explicit past ISO date does not confirm.
- Retries wait for an operator. They are not scheduled in the background.
- The dashboard distinguishes simulated rows with a badge. It does not render evidence excerpts.

## Troubleshooting

| Symptom | What to check |
| --- | --- |
| Health reports a short API key | `API_KEY` must be at least 16 characters. |
| Dashboard runs but **Run demonstration** returns 401 | Enter the API key. Mutations require `X-API-Key`. |
| Live start returns 403 | `DEMO_MODE` is still true, `ALLOW_REAL_CALLS` is false, Vapi settings are incomplete, or `confirm_real_calls` was not true. |
| A technician fails before any call | The number is missing from `AUTHORIZED_TEST_NUMBERS`, or another call to that number is already in flight. |
| Webhooks return 401 | The assistant credential does not match `VAPI_WEBHOOK_SECRET`, or the server URL was set only on the create-call request. |
| A call ends in Vapi but the row stays `awaiting_report` | The assistant is not sending `end-of-call-report`, or the public URL is not reaching `/webhooks/vapi`. |
| Sheet cells do not change | `sheets_sync_status` is `failed`. Read `last_error`, confirm the service account can edit the sheet, then `POST /api/sync/sheets`. |
| Duplicate webhook changed nothing | Expected. The event key is already stored. |
| `python` is not found | Install Python 3.12 and reopen the shell before creating the virtual environment. |
