/* Sentinel worker wallet (/app) — vanilla JS, no build step.
 * All server data is untrusted text: it enters the page only through
 * textContent / DOM nodes created here, never through innerHTML. */

"use strict";

const state = {
  userId: null,
  displayName: null,
  consentId: null,
  validationId: null,
  validationStatus: null,
  validationDetail: null,
  record: null,
  presentation: null,
  hideable: [],
};

/* ---------- DOM helpers (same pattern as review.js) ---------- */

function appendChildren(node, children) {
  for (const child of children) {
    if (child === null || child === undefined || child === false) continue;
    if (Array.isArray(child)) appendChildren(node, child);
    else if (child instanceof Node) node.appendChild(child);
    else node.appendChild(document.createTextNode(String(child)));
  }
}

function h(tag, props, ...children) {
  const node = document.createElement(tag);
  for (const [key, value] of Object.entries(props || {})) {
    if (value === null || value === undefined || value === false) continue;
    if (key === "class") node.className = value;
    else if (key === "text") node.textContent = value;
    else if (key === "dataset") Object.assign(node.dataset, value);
    else if (key === "title") node.title = value;
    else if (key.startsWith("on") && typeof value === "function") {
      node.addEventListener(key.slice(2), value);
    } else if (value === true) node.setAttribute(key, "");
    else node.setAttribute(key, String(value));
  }
  appendChildren(node, children);
  return node;
}

const $ = (id) => document.getElementById(id);

function showError(message, target) {
  const box = target || $("flow-error");
  box.textContent = message;
  box.hidden = false;
}

function clearError(target) {
  const box = target || $("flow-error");
  box.textContent = "";
  box.hidden = true;
}

async function api(path, options) {
  const response = await fetch(path, {
    headers: { "Content-Type": "application/json" },
    ...options,
  });
  let body = null;
  try {
    body = await response.json();
  } catch {
    body = null;
  }
  if (!response.ok) {
    const detail = body && body.error ? `${body.error.code}: ${body.error.message}` : response.status;
    const error = new Error(detail);
    error.code = body && body.error ? body.error.code : null;
    throw error;
  }
  return body;
}

function pct(bp) {
  const value = Number(bp);
  if (!Number.isFinite(value)) return "—";
  return `${Math.floor(value / 100)}.${String(value % 100).padStart(2, "0")}%`;
}

function toggle(sectionId, visible) {
  $(sectionId).hidden = !visible;
}

/* ---------- step 1: load logs ---------- */

async function loadLogs() {
  clearError();
  const persona = $("persona").value;
  try {
    const result = await api(`/api/demo/ingest/${persona}`, { method: "POST" });
    state.userId = result.user_id;
    state.displayName = null;
    const box = $("load-result");
    box.textContent = "";
    box.hidden = false;
    box.append(
      h("p", {}, `Loaded batch `, h("strong", { text: result.batch_id }),
        ` (${result.event_count} events) — integrity `,
        h("strong", { text: result.status }), "."),
      h("p", { class: "muted mono", text: `user ${result.user_id} · seed ${result.seed}` })
    );
    await loadSessions();
  } catch (error) {
    showError(`Could not load logs — ${error.message}`);
  }
}

/* ---------- step 2: sessions + consent ---------- */

async function loadSessions() {
  try {
    const data = await api(`/api/users/${state.userId}/sessions`);
    state.displayName = data.display_name;
    const list = $("session-list");
    list.textContent = "";
    for (const session of data.sessions) {
      const label = h("label", { class: "session-pick" },
        h("input", { type: "checkbox", checked: true, dataset: { id: session.session_id } }),
        h("span", { class: "mono", text: session.session_id }),
        h("span", { text: ` ${session.events} events · ${session.completed} completed · success ${pct(session.success_bp)} · ${Math.round(session.span_s / 60)} min` })
      );
      list.appendChild(label);
    }
    toggle("step-consent", true);
    toggle("step-run", false);
    toggle("step-issue", false);
    toggle("step-share", false);
    toggle("step-card", false);
    toggle("run-findings", false);
    toggle("summary-box", false);
  } catch (error) {
    showError(`Could not list sessions — ${error.message}`);
  }
}

function pickedSessions() {
  return Array.from(document.querySelectorAll("#session-list input:checked"))
    .map((node) => node.dataset.id);
}

async function giveConsent() {
  clearError();
  const sessionIds = pickedSessions();
  if (!sessionIds.length) {
    showError("Tick at least one session to consent to.");
    return;
  }
  try {
    const consent = await api("/api/consents", {
      method: "POST",
      body: JSON.stringify({
        user_id: state.userId,
        session_ids: sessionIds,
        purpose: $("purpose").value,
        ttl_days: Number($("ttl-days").value),
      }),
    });
    state.consentId = consent.consent_id;
    const box = $("consent-result");
    box.textContent = "";
    box.hidden = false;
    box.append(
      h("p", {}, "Consent recorded: ", h("strong", { text: consent.consent_id }), "."),
      h("p", { class: "muted", text: `valid until ${consent.expires_at} · purpose: ${consent.purpose}` })
    );
    toggle("step-run", true);
  } catch (error) {
    showError(`Consent refused — ${error.message}`);
  }
}

/* ---------- step 3: run validation ---------- */

async function runValidation() {
  clearError();
  try {
    const run = await api("/api/evidence/run", {
      method: "POST",
      body: JSON.stringify({ consent_id: state.consentId }),
    });
    state.validationId = run.validation_id;
    state.validationStatus = run.status;
    const badge = $("run-status");
    badge.textContent = run.status;
    badge.className = `badge badge-${run.status}`;
    const box = $("run-result");
    box.textContent = "";
    box.hidden = false;
    box.append(
      h("p", {}, `Validation `, h("strong", { text: run.validation_id }), " — score ",
        h("strong", { text: pct(run.score_bp) }), ` (${run.score_bp} bp).`)
    );
    if (run.review_item_id) {
      box.append(h("p", {}, "This case needs a human decision. It is now in the ",
        h("a", { href: "/review", text: "review console" }), "."));
    }
    await showValidationDetail();
    toggle("step-issue", run.status === "verified");
    toggle("step-share", false);
    toggle("step-card", false);
    toggle("run-agent", true);
  } catch (error) {
    showError(`Validation refused — ${error.message}`);
  }
}

function llmSkippedText(reason) {
  const labels = {
    not_triggered: "not triggered (score outside the review band and no R5/R6 finding)",
    no_api_key: "GEMINI_API_KEY is not configured, so the reviewer was skipped",
    invalid_response: "the response was malformed twice and skipped",
    model_error: "the model call failed and was skipped",
    client_error: "the model client could not start",
  };
  return labels[reason] || reason || "skipped";
}

function renderValidationFindings(detail) {
  const box = $("run-findings");
  box.textContent = "";
  const findings = Array.isArray(detail.findings) ? detail.findings : [];
  if (!findings.length) {
    box.appendChild(h("p", { class: "muted", text: "No rule or reviewer finding fired on the consented sessions." }));
  } else {
    box.appendChild(h("p", {}, h("strong", { text: "What was found" })));
    const list = h("ul", { class: "plain-list" });
    for (const finding of findings) {
      const label = finding.rule_id === "LLM"
        ? "LLM Reviewer (advice only)"
        : `${finding.rule_id} · ${finding.title || "rule"}`;
      list.appendChild(h("li", {},
        h("strong", { text: label }), ` (+${finding.weight_bp} bp, ${finding.severity}): `,
        String(finding.explanation || "")
      ));
    }
    box.appendChild(list);
  }
  box.hidden = false;
}

function renderAgentLog(detail) {
  const log = $("agent-log");
  log.textContent = "";
  const agent = detail.agent || {};
  if (agent.mode === "gemini") {
    log.appendChild(h("p", { class: "muted", text: `Evidence Agent ran with ${agent.model || "configured model"} (${agent.calls ?? 0} of ${agent.max_calls ?? "?"} tool calls).` }));
  } else {
    log.appendChild(h("p", {
      class: "muted",
      text: `Deterministic fallback (${agent.fallback_reason || "unavailable"}): every rule ran on every consented session with the same output shape.`,
    }));
  }
  if (agent.notes) {
    log.appendChild(h("p", { class: "muted", text: `Agent notes (untrusted advice): ${agent.notes}` }));
  }
  const entries = Array.isArray(detail.agent_log) ? detail.agent_log : [];
  if (entries.length) {
    const list = h("ol", { class: "agent-steps" });
    for (const entry of entries) {
      const args = entry && entry.args && Object.keys(entry.args).length
        ? JSON.stringify(entry.args)
        : "{}";
      const outcome = entry && entry.error
        ? `error ${entry.error}`
        : `${entry ? entry.result_size : 0} chars`;
      list.appendChild(h("li", {},
        h("strong", { text: String((entry && entry.name) || "tool") }), " ",
        h("span", { class: "mono", text: args }), " ",
        h("span", { class: "muted", text: `→ ${outcome} (${(entry && entry.phase) || "agent"})` })
      ));
    }
    log.appendChild(list);
  } else {
    log.appendChild(h("p", { class: "muted", text: "The deterministic rules R1–R8 ran on your consented sessions and the router decided in code." }));
  }
  if (detail.llm) {
    const llm = detail.llm;
    const count = Array.isArray(llm.findings) ? llm.findings.length : 0;
    log.appendChild(h("p", {
      class: "muted",
      text: `LLM Reviewer advice (never a judge): ${llm.verdict}, confidence ${pct(llm.confidence_bp)} (${llm.confidence_bp} bp), ${count} finding(s)${llm.forced_review ? "; forced human review" : ""}.`,
    }));
    for (const finding of llm.findings || []) {
      log.appendChild(h("p", { class: "muted", text: `Advice finding [${finding.severity}] ${finding.issue}` }));
    }
  } else {
    log.appendChild(h("p", { class: "muted", text: `LLM Reviewer not run: ${llmSkippedText(detail.llm_skipped)}.` }));
  }
  log.appendChild(h("p", { class: "muted", text: `Reasons: ${(detail.route_reasons || []).join("; ")}` }));
}

async function showValidationDetail() {
  try {
    const detail = await api(`/api/validations/${state.validationId}`);
    state.validationDetail = detail;
    renderValidationFindings(detail);
    renderAgentLog(detail);
  } catch (error) {
    showError(`Could not load validation detail — ${error.message}`);
  }
}

/* ---------- step 4: issue record + revoke ---------- */

async function issueRecord() {
  clearError();
  try {
    const record = await api("/api/records", {
      method: "POST",
      body: JSON.stringify({ validation_id: state.validationId }),
    });
    state.record = record;
    state.hideable = record.hideable_fields || [];
    try {
      window.localStorage.setItem("sentinel:lastRecord", record.record_id);
    } catch {
      /* storage is optional */
    }
    const box = $("record-result");
    box.textContent = "";
    box.hidden = false;
    const operatorLink = h("a", {
      href: `/issue?record=${encodeURIComponent(record.record_id)}`,
      class: "btn btn-ghost",
      text: "Anchor on Sepolia (operator page) →",
    });
    box.append(
      h("p", {}, "Record issued: ", h("strong", { text: record.record_id }), "."),
      h("p", { class: "muted", text: `signed ${record.issued_at} · expires ${record.expires_at}` }),
      h("p", { class: "muted mono", text: `record_hash ${record.record_hash}` }),
      h("p", {}, operatorLink),
      h("p", { class: "muted", text: "The operator page connects MetaMask and anchors only this 32-byte record hash on Sepolia." })
    );
    toggle("revoke-box", true);
    toggle("step-share", true);
    toggle("step-card", false);
    await loadSummary();
  } catch (error) {
    showError(`Record refused — ${error.message}`);
  }
}

async function loadSummary() {
  if (!state.record) return;
  const box = $("summary-box");
  const lang = $("summary-lang").value;
  try {
    const data = await api(`/api/summary/${encodeURIComponent(state.record.record_id)}?lang=${encodeURIComponent(lang)}`);
    $("summary-text").textContent = data.summary;
    $("summary-limitations").textContent = data.limitations;
  } catch (error) {
    $("summary-text").textContent = `Summary unavailable — ${error.message}`;
    $("summary-limitations").textContent = "";
  }
  box.hidden = false;
}

async function revokeRecord() {
  clearError();
  const reason = $("revoke-reason").value.trim();
  if (!reason) {
    showError("A reason is required to revoke a record.");
    return;
  }
  try {
    const done = await api(`/api/records/${state.record.record_id}/revoke`, {
      method: "POST",
      body: JSON.stringify({ reason }),
    });
    const box = $("record-result");
    box.append(h("p", { class: "alert alert-error", text: `Revoked at ${done.revoked_at} (${done.reason}). Every existing presentation now fails verification.` }));
    toggle("step-share", false);
    toggle("step-card", false);
    toggle("revoke-box", false);
  } catch (error) {
    showError(`Revoke refused — ${error.message}`);
  }
}

/* ---------- step 5: presentation + card ---------- */

function chosenFields() {
  const picked = [];
  const map = {
    "field-name": "name",
    "field-college": "college",
    "field-skills": "skills",
    "field-stats": "stats",
    "field-summary-en": "summary_en",
    "field-summary-hi": "summary_hi|mr",
    "field-limitations": "limitations",
  };
  for (const [id, name] of Object.entries(map)) {
    if ($(id).checked) picked.push(name);
  }
  return picked;
}

async function createPresentation() {
  clearError();
  const fields = chosenFields();
  if (!fields.length) {
    showError("Pick at least one field to reveal (limitations is a good default).");
    return;
  }
  try {
    const presentation = await api("/api/presentations", {
      method: "POST",
      body: JSON.stringify({
        record_id: state.record.record_id,
        fields,
        audience: $("audience").value.trim(),
        ttl_minutes: Number($("ttl-minutes").value),
      }),
    });
    state.presentation = presentation;
    const box = $("share-result");
    box.textContent = "";
    box.hidden = false;
    const link = `${window.location.origin}${presentation.verify_path}`;
    const anchor = h("a", { href: presentation.verify_path, class: "mono", text: link });
    box.append(
      h("p", {}, "Presentation for ", h("strong", { text: presentation.audience }), ":"),
      h("p", {}, anchor),
      h("p", { class: "muted", text: `revealed: ${presentation.fields.join(", ")} · expires ${presentation.expires_at}` }),
      h("p", { class: "muted", text: "Open it in a private window to see what the employer sees." })
    );
    await renderCard(link);
  } catch (error) {
    showError(`Presentation refused — ${error.message}`);
  }
}

async function renderCard(link) {
  toggle("step-card", true);
  const slot = $("share-card");
  slot.textContent = "";
  let revealed = {};
  try {
    const body = await api(`/api/presentations/${state.presentation.presentation_id}`);
    for (const disclosure of body.disclosures || []) {
      if (Array.isArray(disclosure) && disclosure.length === 3) revealed[disclosure[1]] = disclosure[2];
    }
  } catch {
    revealed = {};
  }
  const expires = new Date(state.presentation.expires_at + "Z");
  const card = window.SentinelCard.buildCard({
    issuer: "sentinel-demo",
    validationStatus: state.validationStatus,
    revealed,
    audience: state.presentation.audience,
    expiresLabel: expires.toLocaleString(),
    recordHash: state.record.record_hash,
    qrUrl: `/api/presentations/${state.presentation.presentation_id}/qr`,
  });
  slot.appendChild(card);
  const copy = $("copy-link");
  copy.onclick = () => navigator.clipboard.writeText(link).then(() => { copy.textContent = "Copied!"; });
  if (window.htmlToImage && typeof window.htmlToImage.toPng === "function") {
    const download = $("download-card");
    download.hidden = false;
    download.onclick = async () => {
      try {
        const dataUrl = await window.htmlToImage.toPng(card);
        const a = document.createElement("a");
        a.href = dataUrl;
        a.download = `sentinel-card-${state.presentation.presentation_id}.png`;
        a.click();
      } catch {
        download.hidden = true;
      }
    };
  }
}

/* ---------- wire up ---------- */

function boot() {
  $("load-logs").addEventListener("click", loadLogs);
  $("select-all-sessions").addEventListener("click", () => {
    document.querySelectorAll("#session-list input").forEach((node) => { node.checked = true; });
  });
  $("select-none-sessions").addEventListener("click", () => {
    document.querySelectorAll("#session-list input").forEach((node) => { node.checked = false; });
  });
  $("give-consent").addEventListener("click", giveConsent);
  $("run-validation").addEventListener("click", runValidation);
  $("issue-record").addEventListener("click", issueRecord);
  $("revoke-record").addEventListener("click", revokeRecord);
  $("summary-lang").addEventListener("change", loadSummary);
  $("create-presentation").addEventListener("click", createPresentation);
}

document.addEventListener("DOMContentLoaded", boot);
