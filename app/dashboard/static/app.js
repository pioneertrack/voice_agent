const state = { key: sessionStorage.getItem("outreach_api_key") || "", reviewId: null };

const stats = [
  ["technicians", "Technicians"],
  ["calls_initiated", "Calls initiated"],
  ["calls_completed", "Completed"],
  ["calls_unanswered", "Unanswered"],
  ["calls_failed", "Failed"],
  ["confirmed_available", "Confirmed"],
  ["unavailable", "Unavailable"],
  ["callbacks", "Callbacks"],
  ["manual_review", "Needs review"],
  ["sync_failures", "Sync failures"],
];

function headers(json = true) {
  const value = { "X-API-Key": state.key };
  if (json) value["Content-Type"] = "application/json";
  return value;
}

function localTime(value) {
  if (!value) return "—";
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return value;
  return date.toLocaleString(undefined, { dateStyle: "medium", timeStyle: "short" });
}

function badge(value) {
  const text = value || "unknown";
  return `<span class="badge ${text}">${text.replaceAll("_", " ")}</span>`;
}

async function load() {
  const params = new URLSearchParams();
  const campaign = document.querySelector("#filter-campaign").value;
  const status = document.querySelector("#filter-status").value;
  const availability = document.querySelector("#filter-availability").value;
  const query = document.querySelector("#filter-query").value.trim();
  if (campaign) params.set("campaign_id", campaign);
  if (status) params.set("call_status", status);
  if (availability) params.set("availability_status", availability);
  if (query) params.set("q", query);
  const [health, dashboard] = await Promise.all([
    fetch("/health").then((response) => response.json()),
    fetch(`/api/dashboard?${params}`).then((response) => response.json()),
  ]);
  render(health, dashboard);
}

function render(health, dashboard) {
  const pill = document.querySelector("#mode-pill");
  pill.textContent = dashboard.mode.label;
  const banner = document.querySelector("#banner");
  if (dashboard.mode.demo_mode) {
    banner.textContent = "Demonstration mode. These rows are synthetic and no phone call will be placed.";
  } else if (dashboard.mode.real_calls_armed) {
    banner.textContent = "Live calling is armed. A campaign still requires confirmation and an authorized test number.";
  } else {
    banner.textContent = "Live calling is off. Results shown here come from saved campaigns.";
  }
  if (health.problems && health.problems.length) {
    banner.textContent += ` Configuration: ${health.problems[0]}`;
  }
  document.querySelector("#stats").innerHTML = stats
    .map(([key, label]) => `<div class="stat"><span>${label}</span><strong>${dashboard.totals[key] ?? 0}</strong></div>`)
    .join("");
  fillSelect("#filter-campaign", dashboard.campaigns.map((item) => [item.id, item.name]), "All");
  const statuses = ["pending", "queued", "ringing", "in_progress", "awaiting_report", "completed", "unanswered", "busy", "voicemail", "failed"];
  fillSelect("#filter-status", statuses.map((item) => [item, item.replaceAll("_", " ")]), "All");
  const availabilities = ["unknown", "confirmed", "tentative", "unavailable", "callback_requested"];
  fillSelect("#filter-availability", availabilities.map((item) => [item, item.replaceAll("_", " ")]), "All");
  document.querySelector("#technicians").innerHTML = dashboard.technicians
    .map((item) => `<tr>
      <td><strong>${escapeHtml(item.name)}</strong><br><span class="muted">${escapeHtml(item.technician_id)} · ${escapeHtml(item.phone_masked)}</span>
        ${item.is_synthetic ? '<br><span class="badge simulated">synthetic</span>' : ""}</td>
      <td>${badge(item.call_status)}<br><span class="muted">${item.call_attempt_count} attempt(s)</span></td>
      <td>${badge(item.availability_status)}<br><span class="muted">${escapeHtml(item.available_date || "")} ${escapeHtml(item.available_time_window || "")}</span></td>
      <td>${escapeHtml(item.job_acceptance)}</td>
      <td>${localTime(item.updated_at)}${item.last_error ? `<br><span class="error">${escapeHtml(item.last_error)}</span>` : ""}</td>
      <td>${item.manual_review_required && item.latest_result_id ? `<button data-review="${item.latest_result_id}" data-summary="${escapeHtml(item.call_summary || "")}">Review</button>` : ""}</td>
    </tr>`)
    .join("");
  document.querySelector("#activity").innerHTML = dashboard.activity
    .map((item) => `<li>
      <strong>${escapeHtml(item.technician_name || item.technician_id)}</strong>
      ${badge(item.status)}
      ${item.is_simulated ? '<span class="badge simulated">simulated</span>' : ""}
      <div class="muted">${localTime(item.created_at)} · attempt ${item.attempt_number}</div>
      <div>${escapeHtml(item.result?.summary || item.error || "")}</div>
      ${item.is_simulated ? `<button data-replay="${item.id}" class="secondary">Replay webhook</button>` : ""}
    </li>`)
    .join("") || "<li>No calls yet.</li>";
  document.querySelectorAll("[data-review]").forEach((button) => {
    button.addEventListener("click", () => openReview(button.dataset.review, button.dataset.summary));
  });
  document.querySelectorAll("[data-replay]").forEach((button) => {
    button.addEventListener("click", () => replay(button.dataset.replay));
  });
}

function fillSelect(selector, pairs, firstLabel) {
  const select = document.querySelector(selector);
  const current = select.value;
  const options = [`<option value="">${firstLabel}</option>`]
    .concat(pairs.map(([value, label]) => `<option value="${escapeHtml(value)}">${escapeHtml(label)}</option>`));
  if (select.dataset.ready === "yes" && select.id !== "filter-campaign") return;
  select.innerHTML = options.join("");
  if ([...select.options].some((option) => option.value === current)) select.value = current;
  if (select.id !== "filter-campaign") select.dataset.ready = "yes";
}

function escapeHtml(value) {
  return String(value)
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;");
}

async function runDemo() {
  const response = await fetch("/api/demo/run", { method: "POST", headers: headers() });
  const body = await response.json();
  showNotice(response.ok ? "Demonstration outreach finished. Results are labeled simulated." : errorText(body));
  await load();
}

async function replay(callId) {
  const response = await fetch("/api/demo/replay", {
    method: "POST",
    headers: headers(),
    body: JSON.stringify({ call_id: callId }),
  });
  const body = await response.json();
  if (response.ok && body.duplicate) showNotice("Duplicate webhook ignored. The stored result was not changed.");
  else showNotice(response.ok ? "Webhook processed." : errorText(body));
  await load();
}

function openReview(resultId, summary) {
  state.reviewId = resultId;
  document.querySelector("#review-summary").textContent = summary || "Review this result.";
  document.querySelector("#review-dialog").showModal();
}

async function submitReview(event) {
  event.preventDefault();
  const decision = document.querySelector("#review-decision").value;
  const payload = { decision, note: document.querySelector("#review-note").value || null };
  if (decision === "correct") {
    payload.availability_status = document.querySelector("#review-status").value;
    payload.available_date = document.querySelector("#review-date").value || null;
    payload.available_time_window = document.querySelector("#review-window").value || null;
  }
  const response = await fetch(`/api/results/${state.reviewId}/review`, {
    method: "POST",
    headers: headers(),
    body: JSON.stringify(payload),
  });
  const body = await response.json();
  document.querySelector("#review-dialog").close();
  showNotice(response.ok ? "Review saved and queued for spreadsheet sync." : errorText(body));
  await load();
}

async function showSheet() {
  const panel = document.querySelector("#sheet-panel");
  const response = await fetch("/api/demo/sheet");
  const body = await response.json();
  panel.hidden = false;
  document.querySelector("#sheet-note").textContent = body.simulated
    ? "In-memory spreadsheet used by demonstration mode. It is not a Google Sheet."
    : `Backend: ${body.backend}`;
  const rows = body.rows || [];
  if (!rows.length) {
    document.querySelector("#sheet-table").innerHTML = "<p>No rows.</p>";
    return;
  }
  const columns = Object.keys(rows[0]);
  document.querySelector("#sheet-table").innerHTML = `<table><thead><tr>${columns.map((column) => `<th>${escapeHtml(column)}</th>`).join("")}</tr></thead><tbody>${
    rows.map((row) => `<tr>${columns.map((column) => `<td>${escapeHtml(row[column] || "")}</td>`).join("")}</tr>`).join("")
  }</tbody></table>`;
}

function showNotice(text) {
  const notice = document.querySelector("#notice");
  notice.hidden = false;
  notice.textContent = text;
}

function errorText(body) {
  return body.error?.message || "The request failed. Check the operator key.";
}

function hint(value, configured) {
  return configured && value ? `Saved ${value}` : "Not set. Enter a value to save one.";
}

function showProblems(problems) {
  const list = document.querySelector("#settings-problems");
  list.innerHTML = (problems || []).map((item) => `<li>${escapeHtml(item)}</li>`).join("");
}

async function toggleCredentials() {
  const panel = document.querySelector("#settings-panel");
  panel.hidden = !panel.hidden;
  if (panel.hidden) return;
  if (!state.key) {
    showNotice("Enter the operator key first. The black run.bat window prints it.");
    document.querySelector("#key-dialog").showModal();
    return;
  }
  const response = await fetch("/api/settings", { headers: headers(false) });
  const body = await response.json();
  if (!response.ok) {
    showNotice(errorText(body));
    return;
  }
  fillSettings(body);
}

function fillSettings(body) {
  document.querySelector("#set-demo").checked = Boolean(body.demo_mode);
  document.querySelector("#set-real").checked = Boolean(body.allow_real_calls);
  document.querySelector("#set-numbers").value = body.authorized_test_numbers || "";
  document.querySelector("#set-company").value = body.company_name || "";
  document.querySelector("#set-job").value = body.job_description || "";
  document.querySelector("#set-window").value = body.proposed_time_window || "";
  document.querySelector("#set-timezone").value = body.display_timezone || "";
  document.querySelector("#set-assistant").value = body.vapi_assistant_id || "";
  document.querySelector("#set-phone").value = body.vapi_phone_number_id || "";
  document.querySelector("#set-server-url").value = body.vapi_server_url || "";
  document.querySelector("#set-transient").checked = Boolean(body.vapi_use_transient_assistant);
  document.querySelector("#set-sheet-id").value = body.google_spreadsheet_id || "";
  document.querySelector("#set-sheet-name").value = body.google_sheet_name || "";
  document.querySelector("#set-api-key").value = "";
  document.querySelector("#set-vapi-key").value = "";
  document.querySelector("#set-webhook").value = "";
  document.querySelector("#set-google-json").value = "";
  document.querySelector("#set-clear-google").checked = false;
  document.querySelector("#set-api-key").placeholder = hint(body.api_key_hint, body.api_key_configured);
  document.querySelector("#set-vapi-key").placeholder = hint(body.vapi_api_key_hint, body.vapi_api_key_configured);
  document.querySelector("#set-webhook").placeholder = hint(body.vapi_webhook_secret_hint, body.vapi_webhook_secret_configured);
  document.querySelector("#set-google-email").textContent = body.google_service_account_email
    ? `Saved account: ${body.google_service_account_email}`
    : "No service account saved.";
  showProblems(body.problems);
}

async function saveSettings(event) {
  event.preventDefault();
  const payload = {
    demo_mode: document.querySelector("#set-demo").checked,
    allow_real_calls: document.querySelector("#set-real").checked,
    authorized_test_numbers: document.querySelector("#set-numbers").value,
    company_name: document.querySelector("#set-company").value,
    job_description: document.querySelector("#set-job").value,
    proposed_time_window: document.querySelector("#set-window").value,
    display_timezone: document.querySelector("#set-timezone").value,
    vapi_assistant_id: document.querySelector("#set-assistant").value.trim(),
    vapi_phone_number_id: document.querySelector("#set-phone").value.trim(),
    vapi_server_url: document.querySelector("#set-server-url").value.trim(),
    vapi_use_transient_assistant: document.querySelector("#set-transient").checked,
    google_spreadsheet_id: document.querySelector("#set-sheet-id").value.trim(),
    google_sheet_name: document.querySelector("#set-sheet-name").value.trim(),
    clear_google_service_account: document.querySelector("#set-clear-google").checked,
  };
  const apiKey = document.querySelector("#set-api-key").value.trim();
  const vapiKey = document.querySelector("#set-vapi-key").value.trim();
  const webhook = document.querySelector("#set-webhook").value.trim();
  const googleJson = document.querySelector("#set-google-json").value.trim();
  if (apiKey) payload.api_key = apiKey;
  if (vapiKey) payload.vapi_api_key = vapiKey;
  if (webhook) payload.vapi_webhook_secret = webhook;
  if (googleJson) payload.google_service_account_json = googleJson;
  const response = await fetch("/api/settings", { method: "PUT", headers: headers(), body: JSON.stringify(payload) });
  const body = await response.json();
  if (!response.ok) {
    showNotice(errorText(body));
    return;
  }
  if (apiKey) {
    state.key = apiKey;
    sessionStorage.setItem("outreach_api_key", apiKey);
    document.querySelector("#api-key").value = apiKey;
  }
  fillSettings(body);
  showNotice(body.warning || "Credentials saved.");
  await load();
}

document.querySelector("#credentials-button").addEventListener("click", toggleCredentials);
document.querySelector("#settings-form").addEventListener("submit", saveSettings);
document.querySelector("#key-button").addEventListener("click", () => document.querySelector("#key-dialog").showModal());
document.querySelector("#save-key").addEventListener("click", () => {
  state.key = document.querySelector("#api-key").value.trim();
  sessionStorage.setItem("outreach_api_key", state.key);
});
document.querySelector("#run-demo").addEventListener("click", runDemo);
document.querySelector("#show-sheet").addEventListener("click", showSheet);
document.querySelector("#review-form").addEventListener("submit", submitReview);
document.querySelector("#review-cancel").addEventListener("click", () => document.querySelector("#review-dialog").close());
["#filter-campaign", "#filter-status", "#filter-availability"].forEach((selector) => {
  document.querySelector(selector).addEventListener("change", load);
});
document.querySelector("#filter-query").addEventListener("input", () => {
  window.clearTimeout(window.__filterTimer);
  window.__filterTimer = window.setTimeout(load, 250);
});
load();
window.setInterval(load, 8000);
