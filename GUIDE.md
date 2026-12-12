# How to use Technician Outreach

This guide is the operator path. Technical layout, API details, and tests stay in [README.md](README.md).

The app calls technicians, records whether they can work, and writes that result onto their row. On this computer it starts in demonstration mode: five fictional people, no phone call, and no Vapi or Google account.

## Start and stop

1. Double-click `run.bat` in `D:\voiceagent`.
2. Wait until the black window says `Uvicorn running on http://127.0.0.1:8000`.
3. Open http://127.0.0.1:8000. The window also opens the page for you.
4. Leave the black window open. Closing it stops the app.

The first run creates a virtual environment, installs dependencies, and writes a local `.env`. Python 3.12 or newer must already be installed. There is no `main.py`; `run.bat` is the launcher.

The status pill should say **Demonstration data**. The banner says no phone call will be placed.

## The operator key

The black window prints a line that starts with `Operator key:`. That key belongs to this app. It is not a Vapi or Google password.

1. Click **Operator key**.
2. Paste the key.
3. Click **Save**.

The key stays in this browser tab. Buttons that change data, including **Run demonstration outreach** and **Credentials**, need it. If a button says the key is missing or invalid, paste it again.

## Test with no outside accounts

You do not fill in Vapi or Google for this test. Leave **Demonstration mode** checked.

1. Click **Run demonstration outreach**.
2. Wait until the notice says the demonstration finished.
3. Read the technician table and **Recent activity**.
4. Click **View spreadsheet**. That preview is an in-memory sheet, not Google Sheets.

| Name | What you should see |
| --- | --- |
| Avery Chen | Confirmed for Tuesday afternoon, 2026-10-27, 12:00–17:00, and accepted |
| Blake Ortiz | Unavailable |
| Casey Nguyen | Callback tomorrow afternoon |
| Drew Patel | Tentative, needs review. Availability is not confirmed |
| Ellis Brooks | Unanswered |

Every one of these rows is marked synthetic or simulated. Drew's sample provider payload says "confirmed," and the app still refuses to confirm it, because the spoken answer was "Maybe. I'm not sure."

Click **Replay webhook** on a simulated call. The second delivery is ignored and the result does not change.

Use the filters for campaign, call status, availability, or a name. Timestamps use your browser's timezone. Stored times are UTC.

To review Drew, click **Review** on that row. Approving the extracted result keeps it tentative. Correcting it to confirmed requires a real date that is not in the past.

## What the screen is telling you

| Label | Meaning |
| --- | --- |
| Confirmed | The technician clearly accepted and a date was established |
| Tentative | They were unsure. This is not a yes |
| Unavailable | They declined |
| Callback | They asked to be called later. Availability was not confirmed |
| Unanswered, busy, voicemail, failed | No usable conversation |
| Needs review | A person should read the result before anyone treats it as final |
| Sync failure | The result is saved in the app, and the spreadsheet write still needs a retry |

A confirmed result requires the technician's own words plus a valid date. The model cannot confirm a vague answer by itself.

## Save real-world credentials

Still leave **Demonstration mode** on while you paste secrets. Saving them does not dial anyone until that box is cleared and a live campaign is started.

Click **Credentials**, then **Save credentials** when the form is complete.

| Field | What to paste |
| --- | --- |
| New operator key | Leave blank unless you want to replace the key printed by `run.bat` |
| Demonstration mode | On for practice. Off only for a live test |
| Allow real calls | On only when you are ready to dial |
| Authorized test numbers | The one handset you may call, such as `+15551234567` |
| Company, job, time window, timezone | What the assistant is allowed to say |
| Vapi API key | Private key from the Vapi dashboard |
| Assistant id | Id of the saved assistant |
| Phone number id | An outbound number imported from Twilio, Telnyx, or DIDWW |
| Webhook secret | A secret you choose, then set on the Vapi assistant |
| Public webhook URL | The public `https://…/webhooks/vapi` address, if you use a transient assistant |
| Spreadsheet id | The id in the Google Sheet URL |
| Tab name | Usually `Technicians` |
| Service-account JSON | The whole JSON key file from Google Cloud |

Secret boxes stay empty after a save. A short hint means a value is already stored. Leave a secret blank to keep it. The full values go into `.env`. The Google JSON file goes into `secrets\google-service-account.json`. Do not commit either file.

The list under the form is the configuration check. Fix those lines before a live call.

## Place one real call

**Run demonstration outreach** never places a real call, even after credentials are saved. A live call is a separate request.

Before that request:

1. In Google Cloud, enable the Google Sheets API, create a service account, and share the spreadsheet with that account as an editor.
2. On the `Technicians` tab, add one row with `technician_id`, `name`, and `phone_number`. Use the same number you put in **Authorized test numbers**. Copy the header row from `templates/technicians_template.csv` if the tab is empty.
3. In Vapi, create an assistant from `config/vapi_assistant.json`. The conversation model in that file is OpenAI `gpt-4.1`. Vapi runs it. This app does not call OpenAI itself.
4. Import an outbound phone number. A free Vapi number cannot dial out.
5. Vapi must be able to reach this app. `http://127.0.0.1:8000` is not reachable from the internet. Use a tunnel such as `ngrok http 8000`, then set the assistant's server URL to `https://YOUR-TUNNEL/webhooks/vapi`.
6. Set the assistant credential to the same webhook secret saved in **Credentials**. Put that URL on the saved assistant in Vapi.
7. In **Credentials**, clear **Demonstration mode**, check **Allow real calls**, and save. The banner should say live calling is armed. If Google cannot be opened, stop and read the warning under the form.

Then, in PowerShell, paste the operator key and the technician id from the sheet:

```powershell
$key = "paste-the-operator-key"
$headers = @{ "X-API-Key" = $key }
$body = @{
  name = "Authorized test"
  technician_ids = @("your-technician-id")
  simulate = $false
} | ConvertTo-Json
$campaign = Invoke-RestMethod http://127.0.0.1:8000/api/campaigns -Method Post -Headers $headers -Body $body -ContentType "application/json"
Invoke-RestMethod "http://127.0.0.1:8000/api/campaigns/$($campaign.id)/start" -Method Post -Headers $headers -Body '{"confirm_real_calls": true}' -ContentType "application/json"
```

Answer the phone. The assistant says it is automated and asks about the proposed work. It does not promise a job or a payment. When the call ends, refresh the dashboard. That row should not be marked simulated, and the same technician id in Google Sheets should show the availability, summary, and call status.

A number that is not on the authorized list is marked failed and is not dialed. If `confirm_real_calls` is left out, the campaign stays a draft and nothing is dialed.

Call only a number you are allowed to dial.

## Cost for a small monthly run

There is no fee for this application. Vapi hosting is $0.05 per minute, and speech, the OpenAI model, and the voice are billed on top. Using the ranges on [vapi.ai/pricing](https://vapi.ai/pricing), 20 technicians at about 2 minutes each is roughly $3 to $6 before the phone carrier. The carrier adds the number rental and the outbound minutes. Retries cost another call. Confirm the current prices before quoting a client. No paid call was measured from this project.

## If something looks wrong

| What you see | What to do |
| --- | --- |
| The page will not load | Start `run.bat` again and use http://127.0.0.1:8000. `py main.py` is not a start command. |
| A button returns an error about the key | Paste the operator key from the black window again. |
| The demonstration button runs, but you expected a phone call | That button is simulated on purpose. Use the live steps above. |
| Live start is rejected | Demonstration mode is still on, **Allow real calls** is off, a Vapi field is empty, or the start request did not include `confirm_real_calls: true`. |
| The call happens in Vapi but the row never updates | The public URL is not reaching `/webhooks/vapi`, or the webhook secret does not match. |
| The spreadsheet cells do not change | Read the error on the technician row. Confirm the service account can edit the sheet, then save credentials again or retry sync. |
| Port 8000 is already in use | Close the older black window, then start `run.bat` once. |
