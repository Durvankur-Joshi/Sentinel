/* Sentinel worker check (/app) — vanilla JS, no build step.
 * All server data is untrusted text: it enters the page only through
 * textContent / DOM nodes created here, never through innerHTML. */

"use strict";

const LIMITATIONS_FALLBACK =
  "This record shows that the listed work sessions existed in the platform's logs, passed " +
  "automated and, where noted, human checks, and have not been changed since issue. It does " +
  "not prove who did the work or that the person has the skill.";

const state = {
  demoMode: false,
  personas: [],
  personaId: null,
  userId: null,
  displayName: null,
  consentId: null,
  validationId: null,
  validationStatus: null,
  validationDetail: null,
  record: null,
  presentation: null,
  hideable: [],
  eventsById: {},
  pollTimer: null,
  claimSamples: [],
};

const EXPECTED_OUTCOME = {
  genuine: "verified",
  padded: "needs_review",
  scripted_fake: "flagged",
  unverifiable: "unverifiable",
  genuine_fast_expert: "verified",
  genuine_night_owl: "needs_review",
  careful_faker: "needs_review",
};

const EXPECTED_LABEL = {
  verified: "Expected: verified",
  needs_review: "Expected: needs review",
  flagged: "Expected: flagged",
  unverifiable: "Expected: unverifiable",
};

/* ---------- DOM + format helpers (same pattern as review.js) ---------- */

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

function showError(targetId, message) {
  const box = typeof targetId === "string" ? $(targetId) : targetId;
  if (!box) return;
  box.textContent = message;
  box.hidden = false;
}

function clearError(targetId) {
  const box = typeof targetId === "string" ? $(targetId) : targetId;
  if (!box) return;
  box.textContent = "";
  box.hidden = true;
}

async function api(path, options) {
  const opts = { ...(options || {}) };
  const headers = { ...(opts.headers || {}) };
  if (!(opts.body instanceof FormData) && !headers["Content-Type"]) {
    headers["Content-Type"] = "application/json";
  }
  opts.headers = headers;
  const response = await fetch(path, opts);
  let body = null;
  try {
    body = await response.json();
  } catch {
    body = null;
  }
  if (!response.ok) {
    const message =
      body && body.error && body.error.message
        ? body.error.message
        : `The request failed (HTTP ${response.status}).`;
    const error = new Error(message);
    error.code = body && body.error ? body.error.code : null;
    error.status = response.status;
    throw error;
  }
  return body;
}

async function busy(button, label, work) {
  if (!button) return work();
  const original = button.textContent;
  button.disabled = true;
  button.setAttribute("aria-busy", "true");
  if (label) button.textContent = label;
  try {
    return await work();
  } finally {
    button.disabled = false;
    button.removeAttribute("aria-busy");
    if (label) button.textContent = original;
  }
}

function pct(bp) {
  const value = Number(bp);
  if (!Number.isFinite(value)) return "—";
  return `${Math.floor(value / 100)}.${String(value % 100).padStart(2, "0")}%`;
}

function toggle(id, visible) {
  const node = $(id);
  if (node) node.hidden = !visible;
}

const MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];

function parseIso(iso) {
  if (typeof iso !== "string" || !iso) return null;
  const date = new Date(iso);
  return Number.isNaN(date.getTime()) ? null : date;
}

function dateLabel(iso) {
  const date = parseIso(iso);
  if (!date) return typeof iso === "string" ? iso : "—";
  return `${date.getUTCDate()} ${MONTHS[date.getUTCMonth()]} ${date.getUTCFullYear()}`;
}

function timeLabel(iso) {
  const date = parseIso(iso);
  if (!date) return "";
  const hh = String(date.getUTCHours()).padStart(2, "0");
  const mm = String(date.getUTCMinutes()).padStart(2, "0");
  return `${hh}:${mm} UTC`;
}

function dateTimeLabel(iso) {
  const date = parseIso(iso);
  if (!date) return typeof iso === "string" ? iso : "—";
  return `${dateLabel(iso)}, ${timeLabel(iso)}`;
}

function durationLabel(seconds) {
  const total = Math.max(0, Math.round(Number(seconds) || 0));
  if (total < 60) return `${total} sec`;
  const hours = Math.floor(total / 3600);
  const minutes = Math.round((total % 3600) / 60);
  if (hours > 0) return `${hours} h ${minutes} min`;
  return `${minutes} min`;
}

/* ---------- stepper + URL state ---------- */

function setStep(step) {
  document.querySelectorAll("#stepper li").forEach((item) => {
    const number = Number(item.dataset.step);
    item.classList.toggle("is-done", number < step);
    item.classList.toggle("is-current", number === step);
    if (number === step) item.setAttribute("aria-current", "step");
    else item.removeAttribute("aria-current");
  });
}

function syncUrl() {
  const params = new URLSearchParams();
  if (state.userId) params.set("user", state.userId);
  if (state.consentId) params.set("consent", state.consentId);
  if (state.validationId) params.set("validation", state.validationId);
  if (state.record) params.set("record", state.record.record_id);
  if (state.presentation) params.set("presentation", state.presentation.presentation_id);
  const query = params.toString();
  window.history.replaceState(null, "", `${window.location.pathname}${query ? `?${query}` : ""}`);
}

function scrollToSection(id) {
  const node = $(id);
  if (!node) return;
  node.scrollIntoView({ behavior: "smooth", block: "start" });
}

/* ---------- config + step 1: scenarios ---------- */

async function loadConfig() {
  try {
    const config = await api("/api/config/demo");
    state.demoMode = Boolean(config.demo_mode);
  } catch (error) {
    state.demoMode = false;
    showError("data-error", `Could not read demo settings — ${error.message}`);
  }
  const button = $("load-demo-scenarios");
  button.hidden = !state.demoMode;
  $("seed-disabled").hidden = state.demoMode;
}

async function loadPersonas() {
  clearError("data-error");
  $("persona-status").textContent = "Loading scenarios…";
  try {
    const data = await api("/api/demo/personas");
    state.personas = Array.isArray(data.personas) ? data.personas : [];
    renderPersonas();
    $("persona-status").textContent = "";
  } catch (error) {
    $("persona-status").textContent = "";
    showError("data-error", `Could not load scenarios — ${error.message}`);
  }
}

function renderPersonas() {
  const wrap = $("persona-cards");
  wrap.textContent = "";
  $("persona-empty").hidden = state.personas.length > 0;
  for (const persona of state.personas) {
    const button = h("button", {
      class: "btn",
      type: "button",
      text: "Use this scenario",
      onclick: () => loadPersona(persona, button),
    });
    const card = h(
      "article",
      {
        class: `persona-card${state.personaId === persona.id ? " is-selected" : ""}`,
        dataset: { persona: persona.id },
      },
      h("h4", { text: persona.title || persona.id }),
      h("p", { class: "muted", text: persona.description || "" }),
      h("span", { class: "mini-tag", text: EXPECTED_LABEL[EXPECTED_OUTCOME[persona.id]] || "" }),
      button,
    );
    wrap.appendChild(card);
  }
}

function markSelectedPersona(personaId) {
  state.personaId = personaId;
  document.querySelectorAll(".persona-card").forEach((card) => {
    card.classList.toggle("is-selected", card.dataset.persona === personaId);
  });
}

function checkLabels(names) {
  const labels = {
    batch_signature: "signature check failed",
    hash_chain: "hash chain check failed",
    timestamps: "timestamp check failed",
    artifact_hash: "artifact hash check failed",
  };
  return (Array.isArray(names) ? names : []).map((name) => labels[name] || name).join("; ");
}

function resetDownstreamFrom(level) {
  if (level <= 2) {
    state.consentId = null;
  }
  if (level <= 3) {
    state.validationId = null;
    state.validationStatus = null;
    state.validationDetail = null;
    state.eventsById = {};
  }
  if (level <= 4) {
    state.record = null;
    state.presentation = null;
    state.hideable = [];
  }
  stopPolling();
}

function hideDownstreamSections() {
  for (const id of [
    "step-check",
    "step-result",
    "step-share",
    "step-claims",
    "run-result",
    "run-agent",
    "record-actions",
    "share-controls",
    "step-card",
    "seed-result",
    "record-result",
    "share-result",
    "consent-result",
    "result-review",
    "result-limitations-box",
  ]) {
    toggle(id, false);
  }
  $("result-banner").hidden = true;
  $("result-meta").hidden = true;
  $("result-findings").hidden = true;
  $("run-status").textContent = "";
  $("consent-status").textContent = "";
  $("issue-status").textContent = "";
  $("share-status").textContent = "";
  $("issue-record").disabled = false;
  $("issue-record").textContent = "Issue record";
  resetClaimSection();
}

async function loadPersona(persona, button) {
  clearError("data-error");
  $("persona-status").textContent = `Loading ${persona.title || persona.id}…`;
  await busy(button, "Loading…", async () => {
    try {
      const result = await api(`/api/demo/ingest/${encodeURIComponent(persona.id)}`, {
        method: "POST",
      });
      resetDownstreamFrom(1);
      hideDownstreamSections();
      const box = $("load-result");
      box.textContent = "";
      box.hidden = false;
      if (result.status !== "verified") {
        const failed = result.checks
          .filter((check) => !check.ok)
          .map((check) => check.name);
        box.appendChild(
          h(
            "div",
            { class: "status-banner status-unverifiable" },
            h("h4", { text: "Logs failed integrity checks" }),
            h("p", {
              text: `The signed batch for this scenario could not be trusted (${checkLabels(failed) || "integrity check failed"}). No work sessions were stored, so the check cannot continue.`,
            }),
          ),
        );
        $("persona-status").textContent = "";
        return;
      }
      state.userId = result.user_id;
      state.displayName = null;
      markSelectedPersona(persona.id);
      syncUrl();
      box.append(
        h(
          "p",
          {},
          "Loaded ",
          h("strong", { text: `${result.event_count} events` }),
          ` for ${persona.title || persona.id}. `,
          h("strong", { text: "Integrity checks passed" }),
          " (signature, hash chain, timestamps, artifact hash).",
        ),
        h("p", { class: "muted", text: `Worker account: ${result.user_id}` }),
      );
      await loadSessions();
      toggle("step-consent", true);
      setStep(2);
      scrollToSection("step-consent");
    } catch (error) {
      showError("data-error", `Could not load logs — ${error.message}`);
    }
  });
  $("persona-status").textContent = "";
}

async function loadDemoScenarios(button) {
  clearError("data-error");
  $("seed-status").textContent = "Loading demo scenarios…";
  await busy(button, "Loading…", async () => {
    try {
      const result = await api("/api/demo/seed", { method: "POST" });
      const box = $("seed-result");
      box.textContent = "";
      const list = h("ul", { class: "plain-list" });
      const summaries = {
        genuine: "verified record is ready",
        padded: "waiting in the human review queue",
        scripted_fake: "flagged",
        unverifiable: "tampered batch rejected by integrity checks",
      };
      for (const item of result.scenarios || []) {
        let line = summaries[item.scenario] || item.status;
        if (item.scenario === "unverifiable" && Array.isArray(item.failed_checks)) {
          line = `tampered batch rejected (${checkLabels(item.failed_checks)})`;
        }
        list.appendChild(
          h("li", {}, h("strong", { text: item.title || item.scenario }), ` — ${line}`),
        );
      }
      box.append(
        h("p", {}, h("strong", { text: "Demo scenarios loaded." })),
        list,
        h(
          "p",
          {},
          "Open the ",
          h("a", { href: "/review", text: "review console" }),
          " to see the case waiting for a human decision.",
        ),
      );
      box.hidden = false;
      $("seed-status").textContent = "Done.";
    } catch (error) {
      $("seed-status").textContent = "";
      showError("data-error", `Could not load demo scenarios — ${error.message}`);
    }
  });
}

/* ---------- step 2: sessions + consent ---------- */

async function loadSessions() {
  clearError("consent-error");
  const data = await api(`/api/users/${encodeURIComponent(state.userId)}/sessions`);
  state.displayName = data.display_name;
  const userLine = $("consent-user");
  userLine.textContent = `Worker: ${data.display_name || data.user_id} (${data.user_id})`;
  userLine.hidden = false;
  const list = $("session-list");
  list.textContent = "";
  const sessions = Array.isArray(data.sessions) ? data.sessions : [];
  $("session-empty").hidden = sessions.length > 0;
  $("give-consent").disabled = sessions.length === 0;
  for (const session of sessions) {
    const skills = Array.isArray(session.skills) && session.skills.length
      ? session.skills.join(", ")
      : "no skill tags";
    const label = h(
      "label",
      { class: "session-pick session-option" },
      h("input", { type: "checkbox", checked: true, dataset: { id: session.session_id } }),
      h(
        "span",
        { class: "session-info" },
        h("span", {
          class: "session-title",
          text: `${dateTimeLabel(session.start)} · ${durationLabel(session.span_s)} · ${session.events} events`,
        }),
        h("span", {
          class: "session-sub muted",
          text: `Skills: ${skills} · ${session.completed} completed · success ${pct(session.success_bp)}`,
        }),
      ),
    );
    list.appendChild(h("li", { class: "session-item" }, label));
  }
  updateExpiryPreview();
}

function pickedSessions() {
  return Array.from(document.querySelectorAll("#session-list input:checked")).map(
    (node) => node.dataset.id,
  );
}

function updateExpiryPreview() {
  const input = $("ttl-days");
  const days = Number(input.value);
  const label = $("consent-expiry");
  if (!Number.isFinite(days) || days < 1) {
    label.textContent = "Enter a number of days to see when the consent expires.";
    return;
  }
  const when = new Date(Date.now() + days * 86400000);
  label.textContent = `After you consent, it expires ${dateTimeLabel(when.toISOString())}.`;
}

async function giveConsent(event) {
  clearError("consent-error");
  const sessionIds = pickedSessions();
  if (!sessionIds.length) {
    showError("consent-error", "Tick at least one session to consent to.");
    return;
  }
  const button = event && event.currentTarget ? event.currentTarget : $("give-consent");
  $("consent-status").textContent = "Saving consent…";
  await busy(button, "Saving consent…", async () => {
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
      resetDownstreamFrom(2);
      state.consentId = consent.consent_id;
      syncUrl();
      const box = $("consent-result");
      box.textContent = "";
      box.hidden = false;
      box.append(
        h("p", {}, h("strong", { text: "Consent recorded." }), ` Expires ${dateTimeLabel(consent.expires_at)}.`),
        h("p", { class: "muted", text: `Purpose: ${consent.purpose} · ${consent.session_ids.length} session(s) shared` }),
      );
      toggle("step-check", true);
      toggle("step-result", false);
      toggle("step-share", false);
      toggle("run-result", false);
      toggle("run-agent", false);
      toggle("step-card", false);
      toggle("record-actions", false);
      toggle("share-controls", false);
      $("record-result").hidden = true;
      $("share-result").hidden = true;
      resetClaimSection();
      setStep(3);
      scrollToSection("step-check");
    } catch (error) {
      showError("consent-error", `Consent refused — ${error.message}`);
    }
  });
  $("consent-status").textContent = "";
}

/* ---------- step 3 + 4: run, agent log, result ---------- */

const TOOL_SENTENCES = {
  list_consented_sessions: () => "Looked at the sessions you consented to",
  get_session_features: (args) =>
    `Read the summary numbers for session ${args.session_id || "one session"}`,
  run_rule: (args) => {
    const rule = args.rule_id ? `rule ${args.rule_id}` : "one rule";
    return args.session_id
      ? `Checked ${rule} on session ${args.session_id}`
      : `Checked ${rule}`;
  },
  compare_artifacts: () => "Compared two written answers for copied text",
  request_llm_review: () => "Asked the LLM Reviewer for advice (advice only)",
  finalize: () => "Recorded the agent's notes (code decides the final result)",
};

const RULE_PLAIN = {
  R1: "Actions were spaced almost perfectly evenly, which is typical of scripts.",
  R2: "Some completed tasks took less time than that kind of task realistically needs.",
  R3: "Some work events overlap in time, so the logs claim the same person worked on two things at once.",
  R4: "Much of the session was idle or spent on very easy tasks, which looks like padding.",
  R5: "The same written answer was submitted more than once.",
  R6: "Some written answers are very close to reference answers or to each other, which suggests copied text.",
  R7: "Too many tasks were finished in a short burst, or work ran for an unusually long stretch without a real break.",
  R8: "A claimed skill has very little successful work behind it, or task difficulty jumped sharply within a week.",
  LLM: "The LLM Reviewer added a concern as advice. Code decides the status.",
};

function plainToolEntry(entry) {
  if (!entry) return "Used a tool";
  const args = entry.args && typeof entry.args === "object" ? entry.args : {};
  const builder = TOOL_SENTENCES[entry.name];
  let text = builder ? builder(args) : "Used a read-only tool";
  if (entry.error) {
    const errorLabels = {
      budget_exceeded: "the tool-call budget was reached",
      session_not_consented: "that session was not in your consent",
      session_not_found: "that session was not found",
      unknown_rule: "that rule was not recognised",
      invalid_args: "the arguments were not valid",
    };
    text += ` — could not complete this step (${errorLabels[entry.error] || "the tool refused"})`;
  }
  return text;
}

function llmSkippedText(reason) {
  const labels = {
    not_triggered: "not needed, because the score was outside the review band and no duplicate or copied-work finding fired",
    no_api_key: "GEMINI_API_KEY is not configured, so the reviewer was skipped",
    invalid_response: "the response was malformed twice and skipped",
    model_error: "the model call failed and was skipped",
    client_error: "the model client could not start",
  };
  return labels[reason] || reason || "skipped";
}

function renderAgentLog(detail) {
  const log = $("agent-log");
  log.textContent = "";
  const agent = detail.agent || {};
  if (agent.mode === "gemini") {
    log.appendChild(
      h("p", {
        class: "muted",
        text: `Evidence Agent ran with ${agent.model || "the configured model"} and used ${agent.calls ?? 0} of ${agent.max_calls ?? "?"} allowed tool calls.`,
      }),
    );
  } else {
    log.appendChild(
      h("p", {
        class: "muted",
        text: "Evidence Agent ran in automatic fallback: the same read-only checks ran in a fixed order, with the same output.",
      }),
    );
  }
  if (agent.notes) {
    log.appendChild(h("p", { class: "muted", text: `Agent notes (untrusted advice, never a decision): ${agent.notes}` }));
  }
  const entries = Array.isArray(detail.agent_log) ? detail.agent_log : [];
  if (entries.length) {
    const list = h("ol", { class: "agent-steps" });
    for (const entry of entries) {
      list.appendChild(h("li", { text: plainToolEntry(entry) }));
    }
    log.appendChild(list);
  } else {
    log.appendChild(
      h("p", {
        class: "muted",
        text: "The deterministic rules R1–R8 ran on your consented sessions and the router decided in code.",
      }),
    );
  }
  if (detail.llm) {
    const llm = detail.llm;
    const verdicts = {
      consistent: "found no extra concern",
      inconsistent: "raised a concern for a human to look at",
      uncertain: "was uncertain",
    };
    const count = Array.isArray(llm.findings) ? llm.findings.length : 0;
    log.appendChild(
      h("p", {
        class: "muted",
        text: `LLM Reviewer advice (never a decision): ${verdicts[llm.verdict] || llm.verdict}, confidence ${pct(llm.confidence_bp)}, ${count} advice finding(s)${llm.forced_review ? "; asked for human review" : ""}.`,
      }),
    );
    for (const finding of llm.findings || []) {
      log.appendChild(h("p", { class: "muted", text: `Advice finding (${finding.severity}): ${finding.issue}` }));
    }
  } else {
    log.appendChild(
      h("p", { class: "muted", text: `LLM Reviewer not run: ${llmSkippedText(detail.llm_skipped)}.` }),
    );
  }
  toggle("run-agent", true);
  $("run-agent").hidden = false;
}

function renderCheckInfo(detail) {
  const box = $("run-result");
  box.textContent = "";
  const sessions = Array.isArray(detail.sessions) ? detail.sessions.length : 0;
  const events = Array.isArray(detail.sessions)
    ? detail.sessions.reduce((total, session) => total + (Number(session.events_count) || 0), 0)
    : 0;
  box.append(
    h(
      "p",
      {},
      "Check finished on ",
      h("strong", { text: `${sessions} session(s)` }),
      " and ",
      h("strong", { text: `${events} events` }),
      `. Score: ${pct(detail.score_bp)} (${detail.score_bp} out of 10000 points).`,
    ),
    h("p", { class: "muted", text: `Status: ${detail.status}${detail.reviewed ? " (reviewed by a human)" : ""}` }),
  );
  box.hidden = false;
}

const STATUS_INFO = {
  verified: {
    title: "Backed by verified work",
    subtitle: "You can issue a signed record for an employer.",
    detail: "No rule found a blocking problem in the sessions you shared.",
    icon: "✓",
    className: "status-verified",
  },
  needs_review: {
    title: "Sent to a human reviewer",
    subtitle: "A person needs to look at this before a record can be issued.",
    detail: "This page checks again automatically and updates when the reviewer decides.",
    icon: "…",
    className: "status-needs_review",
  },
  flagged: {
    title: "Not enough trustworthy evidence",
    subtitle: "No record can be issued from this check.",
    detail: "The patterns found are clear enough that the logs cannot support a skill record.",
    icon: "!",
    className: "status-flagged",
  },
  unverifiable: {
    title: "Logs failed integrity checks",
    subtitle: "These logs cannot be used as evidence.",
    detail: "One or more integrity checks failed, so no work events from these logs were used.",
    icon: "×",
    className: "status-unverifiable",
  },
};

function plainReviewNote(detail) {
  const review = detail.review;
  if (!review) return "";
  const decision = review.decision === "approve" ? "approved" : "rejected";
  const note = review.note ? ` Note: “${review.note}”` : "";
  return `Human decision: ${decision} by ${review.reviewer} on ${dateTimeLabel(review.decided_at)}.${note}`;
}

function renderResult(detail) {
  stopPolling();
  state.validationDetail = detail;
  state.validationStatus = detail.status;
  if (detail.user_id && !state.userId) state.userId = detail.user_id;
  if (detail.display_name) state.displayName = detail.display_name;
  syncUrl();

  $("result-loading").hidden = true;
  const banner = $("result-banner");
  const info = STATUS_INFO[detail.status] || STATUS_INFO.unverifiable;
  banner.className = `status-banner ${info.className}`;
  banner.hidden = false;
  $("result-status-icon").textContent = info.icon;
  $("result-title").textContent = info.title;
  $("result-subtitle").textContent = info.subtitle;
  let detailText = info.detail;
  if (detail.status === "verified" && detail.review) {
    detailText = `A human reviewer approved this case. ${plainReviewNote(detail)}`;
  } else if (detail.status === "flagged" && detail.review) {
    detailText = `A human reviewer rejected this case. ${plainReviewNote(detail)}`;
  } else if (detail.status === "unverifiable" && Array.isArray(detail.failed_checks)) {
    detailText = `Failed checks: ${checkLabels(detail.failed_checks)}.`;
  }
  $("result-detail").textContent = detailText;

  const next = $("result-next");
  next.textContent = "";
  if (detail.status === "verified") {
    next.appendChild(
      h("button", {
        class: "btn",
        type: "button",
        text: "Issue and share →",
        onclick: () => {
          toggle("step-share", true);
          scrollToSection("step-share");
        },
      }),
    );
  } else if (detail.status === "needs_review") {
    const waiting = h("span", {
      class: "waiting-indicator",
      text: "Waiting for reviewer decision…",
    });
    waiting.appendChild(
      h("span", { class: "waiting-dots", "aria-hidden": "true", text: "" }),
    );
    next.append(
      h("a", { class: "btn", href: "/review", text: "Open the review console →" }),
      waiting,
    );
  }

  const scoreBp = Number(detail.score_bp || 0);
  const meta = $("result-meta");
  meta.textContent = "";
  meta.classList.remove("status-banner");
  meta.append(
    h(
      "p",
      {},
      "Score: ",
      h("strong", { text: `${pct(detail.score_bp)} (${detail.score_bp} out of 10000)` }),
      detail.reviewed ? " · reviewed by a human" : "",
    ),
    h(
      "div",
      { class: "score-gauge", role: "progressbar", "aria-label": "Validation score", "aria-valuemin": 0, "aria-valuemax": 100, "aria-valuenow": String(Math.round(scoreBp / 100)) },
      h("span", { id: "result-score-gauge-fill" }),
    ),
    h("p", {
      class: "muted",
      text: `Checked ${Array.isArray(detail.sessions) ? detail.sessions.length : 0} consented session(s) · rules version ${detail.rules_version || "—"}`,
    }),
  );
  const fill = $("result-score-gauge-fill");
  if (fill) fill.style.width = `${Math.max(0, Math.min(100, scoreBp / 100))}%`;
  const metaGauge = meta.querySelector(".score-gauge");
  if (metaGauge) {
    metaGauge.classList.toggle("is-warn", scoreBp < 8000 && scoreBp >= 5000);
    metaGauge.classList.toggle("is-bad", scoreBp < 5000);
  }
  const reviewBox = $("result-review");
  reviewBox.textContent = "";
  if (detail.review) {
    reviewBox.appendChild(h("p", {}, plainReviewNote(detail)));
    reviewBox.hidden = false;
  } else {
    reviewBox.hidden = true;
  }
  renderFindings(detail);

  const limitations = detail.limitations || LIMITATIONS_FALLBACK;
  $("result-limitations").textContent = limitations;
  $("share-limitations").textContent = limitations;
  toggle("result-limitations-box", true);

  if (detail.status === "verified") {
    toggle("step-share", true);
    toggle("step-claims", true);
    setStep(5);
  } else {
    toggle("step-share", false);
    toggle("step-claims", false);
    setStep(4);
    if (detail.status === "needs_review") startPolling();
  }
  $("result-loading").hidden = true;
  $("result-error").hidden = true;
}

function eventTypeLabel(type) {
  const labels = {
    task_completed: "Task completed",
    workflow_built: "Workflow built",
    problem_solved: "Problem solved",
    idle: "Idle",
    session_start: "Session start",
    session_end: "Session end",
  };
  return labels[type] || type || "Event";
}

function eventDetailText(event) {
  const parts = [
    `${eventTypeLabel(event.type)}`,
    dateTimeLabel(event.started_at),
    `lasted ${durationLabel(event.duration_s)}`,
    `difficulty ${event.difficulty}`,
  ];
  if (Array.isArray(event.skill_tags) && event.skill_tags.length) {
    parts.push(`skills: ${event.skill_tags.join(", ")}`);
  }
  if (event.completed) {
    parts.push(event.success === true ? "completed successfully" : event.success === false ? "completed but not successful" : "completed");
  }
  return parts.join(" · ");
}

function showEventDetail(eventId, inlineBox) {
  const box = inlineBox || $("result-event-detail");
  const event = state.eventsById[eventId];
  box.textContent = "";
  if (!event) {
    box.appendChild(h("p", { class: "muted", text: `Event ${eventId}: details were not included in this result.` }));
  } else {
    box.append(
      h("p", {}, h("strong", { class: "mono", text: eventId }), ` — ${eventDetailText(event)}`),
    );
  }
  box.hidden = false;
}

function eventChips(refs, inlineBox) {
  const wrap = h("span", { class: "evidence-chips" });
  const makeChip = (ref) =>
    h("button", {
      class: "evidence-chip",
      type: "button",
      text: ref,
      title: `Show event ${ref}`,
      onclick: () => showEventDetail(ref, inlineBox),
    });
  const visible = refs.slice(0, 24);
  for (const ref of visible) wrap.appendChild(makeChip(ref));
  if (refs.length > 24) {
    const more = h("details", { class: "more-events" },
      h("summary", { text: `Show ${refs.length - 24} more event reference(s)` }),
    );
    const rest = h("span", { class: "evidence-chips" });
    for (const ref of refs.slice(24)) rest.appendChild(makeChip(ref));
    more.appendChild(rest);
    wrap.appendChild(more);
  }
  return wrap;
}

function renderFindings(detail) {
  const wrap = $("findings-list");
  wrap.textContent = "";
  const findings = Array.isArray(detail.findings) ? detail.findings : [];
  toggle("result-findings", true);
  if (!findings.length) {
    wrap.appendChild(
      h("div", { class: "notice", text: "No rule or reviewer raised a problem on the consented sessions." }),
    );
    return;
  }
  const severityLabels = { high: "serious", medium: "moderate", low: "minor" };
  for (const finding of findings) {
    const ruleId = finding.rule_id || "LLM";
    const plain =
      RULE_PLAIN[ruleId] ||
      (ruleId === "LLM" ? RULE_PLAIN.LLM : "A rule found something worth checking.");
    const refs = Array.isArray(finding.evidence_refs) ? finding.evidence_refs : [];
    const inlineDetail = h("div", { class: "event-detail sub-result", hidden: true });
    const block = h(
      "article",
      { class: `finding severity-${finding.severity || "low"}` },
      h(
        "div",
        { class: "finding-head" },
        h("span", { class: "finding-title", text: finding.title || ruleId }),
        h("span", {
          class: `severity-chip severity-${finding.severity || "low"}`,
          text: severityLabels[finding.severity] || finding.severity || "",
        }),
        h("span", {
          class: "finding-weight",
          text: `${finding.weight_bp || 0} point deduction`,
        }),
      ),
      h("p", { class: "finding-explanation", text: plain }),
    );
    if (finding.explanation && finding.explanation !== plain) {
      block.appendChild(
        h(
          "details",
          { class: "technical-detail" },
          h("summary", { text: "Technical detail" }),
          h("p", { class: "muted", text: finding.explanation }),
        ),
      );
    }
    if (refs.length) {
      block.appendChild(
        h(
          "div",
          { class: "evidence-chips" },
          h("span", { class: "form-hint", text: "Events involved:" }),
          eventChips(refs, inlineDetail),
        ),
      );
    }
    block.appendChild(inlineDetail);
    wrap.appendChild(block);
  }
}

function stopPolling() {
  if (state.pollTimer !== null) {
    window.clearInterval(state.pollTimer);
    state.pollTimer = null;
  }
}

function startPolling() {
  stopPolling();
  const validationId = state.validationId;
  if (!validationId) return;
  state.pollTimer = window.setInterval(async () => {
    try {
      const detail = await api(`/api/validations/${encodeURIComponent(validationId)}`);
      if (state.validationId !== validationId) return;
      const changed =
        detail.status !== state.validationStatus ||
        Boolean(detail.reviewed) !== Boolean(state.validationDetail && state.validationDetail.reviewed);
      if (changed || detail.status !== "needs_review") {
        renderCheckInfo(detail);
        renderResult(detail);
        scrollToSection("step-result");
      }
    } catch (error) {
      stopPolling();
      showError("result-error", `Could not check for the reviewer's decision — ${error.message}`);
    }
  }, 4000);
}

async function loadValidationDetail(validationId) {
  const detail = await api(`/api/validations/${encodeURIComponent(validationId)}`);
  state.validationId = detail.validation_id;
  state.eventsById = {};
  for (const session of detail.sessions || []) {
    for (const event of session.events || []) {
      if (event && event.event_id) state.eventsById[event.event_id] = event;
    }
  }
  if (detail.user_id && !state.userId) state.userId = detail.user_id;
  if (detail.user_id && (!$("session-list").children.length || !state.userId)) {
    state.userId = detail.user_id;
    try {
      await loadSessions();
      toggle("step-consent", true);
    } catch {
      /* session list is helpful but not required to show the result */
    }
  }
  renderCheckInfo(detail);
  renderAgentLog(detail);
  renderResult(detail);
  toggle("step-check", true);
  toggle("step-result", true);
  return detail;
}

async function runValidation(event) {
  clearError("check-error");
  if (!state.consentId) {
    showError("check-error", "Give consent before running the check.");
    return;
  }
  const button = event && event.currentTarget ? event.currentTarget : $("run-validation");
  $("run-status").textContent = "Running the checks on your consented sessions…";
  $("result-loading").hidden = false;
  await busy(button, "Checking your logs…", async () => {
    try {
      const run = await api("/api/evidence/run", {
        method: "POST",
        body: JSON.stringify({ consent_id: state.consentId }),
      });
      state.validationId = run.validation_id;
      state.validationStatus = run.status;
      state.record = null;
      state.presentation = null;
      state.hideable = [];
      $("record-result").hidden = true;
      $("share-result").hidden = true;
      $("step-card").hidden = true;
      $("record-actions").hidden = true;
      $("share-controls").hidden = true;
      $("issue-record").disabled = false;
      $("issue-record").textContent = "Issue record";
      syncUrl();
      $("run-status").textContent = "Check finished. Loading what was found…";
      await loadValidationDetail(run.validation_id);
      toggle("step-result", true);
      scrollToSection("step-result");
    } catch (error) {
      $("result-loading").hidden = true;
      showError("check-error", `Could not run the check — ${error.message}`);
    }
  });
  $("run-status").textContent = "";
}

/* ---------- step 5: issue, summary, revoke, presentation, card ---------- */

async function issueRecord(event) {
  clearError("share-error");
  const button = event && event.currentTarget ? event.currentTarget : $("issue-record");
  $("issue-status").textContent = "Signing your record…";
  await busy(button, "Issuing record…", async () => {
    try {
      const record = await api("/api/records", {
        method: "POST",
        body: JSON.stringify({ validation_id: state.validationId }),
      });
      state.record = record;
      state.hideable = record.hideable_fields || [];
      syncUrl();
      renderRecord(record, false);
      toggle("record-actions", true);
      toggle("share-controls", true);
      toggle("revoke-box", true);
      toggle("step-card", false);
      await loadSummary();
    } catch (error) {
      showError("share-error", `Record refused — ${error.message}`);
    }
  });
  $("issue-status").textContent = "";
  if (state.record) {
    button.disabled = true;
    button.textContent = "Record issued";
  }
}

function renderRecord(record, restored) {
  const box = $("record-result");
  box.textContent = "";
  const issued = restored
    ? `This record was issued on ${dateTimeLabel(record.issued_at)} and expires ${dateTimeLabel(record.expires_at)}.`
    : `Record issued on ${dateTimeLabel(record.issued_at)}; it expires ${dateTimeLabel(record.expires_at)}.`;
  box.append(
    h("p", {}, h("strong", { text: "Signed record ready." }), ` ${issued}`),
    h("p", { class: "muted" }, "Record fingerprint: ", h("span", { class: "mono", text: record.record_hash || "" })),
    h(
      "p",
      {},
      h("a", {
        href: `/issue?record=${encodeURIComponent(record.record_id)}`,
        class: "btn btn-ghost",
        text: "Anchor on Sepolia (operator page) →",
      }),
    ),
    h("p", {
      class: "muted",
      text: "The operator page connects MetaMask and anchors only this 32-byte record hash on Sepolia.",
    }),
  );
  box.hidden = false;
  const issueButton = $("issue-record");
  issueButton.disabled = true;
  issueButton.textContent = "Record issued";
}

async function loadSummary() {
  if (!state.record) return;
  const box = $("summary-box");
  const lang = $("summary-lang").value;
  $("summary-text").textContent = "Loading summary…";
  $("summary-limitations").textContent = "";
  try {
    const data = await api(
      `/api/summary/${encodeURIComponent(state.record.record_id)}?lang=${encodeURIComponent(lang)}`,
    );
    $("summary-text").textContent = data.summary;
    $("summary-limitations").textContent = data.limitations;
  } catch (error) {
    $("summary-text").textContent = `Could not load the summary — ${error.message}`;
  }
  box.hidden = false;
}

async function revokeRecord() {
  clearError("share-error");
  const reason = $("revoke-reason").value.trim();
  if (!reason) {
    showError("share-error", "A reason is required to revoke a record.");
    return;
  }
  try {
    const done = await api(`/api/records/${encodeURIComponent(state.record.record_id)}/revoke`, {
      method: "POST",
      body: JSON.stringify({ reason }),
    });
    $("record-result").appendChild(
      h("p", {
        class: "alert alert-error",
        text: `Record revoked on ${dateTimeLabel(done.revoked_at)} (${done.reason}). Existing share links now fail verification.`,
      }),
    );
    toggle("share-controls", false);
    toggle("step-card", false);
    toggle("revoke-box", false);
    state.presentation = null;
    syncUrl();
  } catch (error) {
    showError("share-error", `Revoke refused — ${error.message}`);
  }
}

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

const FIELD_LABELS = {
  name: "name",
  college: "college",
  skills: "skills",
  stats: "stats",
  summary_en: "summary (English)",
  "summary_hi|mr": "summary (Hindi / Marathi)",
  limitations: "limitations",
};

function renderPresentation(presentation) {
  const box = $("share-result");
  box.textContent = "";
  const link = `${window.location.origin}${presentation.verify_path}`;
  const safePath = /^\/v\/[A-Za-z0-9_-]+$/.test(presentation.verify_path) ? presentation.verify_path : "#";
  const fields = (presentation.fields || []).map((name) => FIELD_LABELS[name] || name);
  box.append(
    h("p", {}, "Share link for ", h("strong", { text: presentation.audience || "the audience" }), ":"),
    h("p", {}, h("a", { href: safePath, class: "mono", text: link })),
    h("p", {
      class: "muted",
      text: `Revealed: ${fields.join(", ") || "nothing"} · expires ${dateTimeLabel(presentation.expires_at)}`,
    }),
    h("p", { class: "muted", text: "Open it in a private window to see what the employer sees." }),
  );
  box.hidden = false;
  toggle("step-card", true);
}

async function createPresentation(event) {
  clearError("share-error");
  const fields = chosenFields();
  if (!fields.length) {
    showError("share-error", "Pick at least one field to reveal (limitations is a good default).");
    return;
  }
  if (!state.record) {
    showError("share-error", "Issue a record before creating a share link.");
    return;
  }
  const button = event && event.currentTarget ? event.currentTarget : $("create-presentation");
  $("share-status").textContent = "Creating share link…";
  await busy(button, "Creating link…", async () => {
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
      syncUrl();
      renderPresentation(presentation);
      const link = `${window.location.origin}${presentation.verify_path}`;
      await renderCard(link);
    } catch (error) {
      showError("share-error", `Could not create the share link — ${error.message}`);
    }
  });
  $("share-status").textContent = "";
}

async function renderCard(link) {
  if (!state.presentation) return;
  toggle("step-card", true);
  const slot = $("share-card");
  slot.textContent = "";
  let revealed = {};
  let body = null;
  try {
    body = await api(`/api/presentations/${encodeURIComponent(state.presentation.presentation_id)}`);
    for (const disclosure of body.disclosures || []) {
      if (Array.isArray(disclosure) && disclosure.length === 3) revealed[disclosure[1]] = disclosure[2];
    }
  } catch {
    revealed = {};
  }
  const expires = parseIso(state.presentation.expires_at);
  const expiredLabel = expires ? expires.toLocaleString() : "unknown";
  const card = window.SentinelCard.buildCard({
    issuer: "sentinel-demo",
    validationStatus: state.validationStatus || "verified",
    revealed,
    audience: state.presentation.audience || "the audience",
    expiresLabel: expiredLabel,
    recordHash: state.record ? state.record.record_hash : "",
    qrUrl: `/api/presentations/${encodeURIComponent(state.presentation.presentation_id)}/qr`,
  });
  slot.appendChild(card);
  const copy = $("copy-link");
  copy.onclick = () =>
    navigator.clipboard.writeText(link).then(() => {
      copy.textContent = "Copied!";
      window.setTimeout(() => {
        copy.textContent = "Copy link";
      }, 2000);
    });
  if (window.htmlToImage && typeof window.htmlToImage.toPng === "function") {
    const download = $("download-card");
    download.hidden = false;
    download.onclick = async () => {
      try {
        const dataUrl = await window.htmlToImage.toPng(card);
        const anchor = document.createElement("a");
        anchor.href = dataUrl;
        anchor.download = `sentinel-card-${state.presentation.presentation_id}.png`;
        anchor.click();
      } catch {
        download.hidden = true;
      }
    };
  }
}

/* ---------- step 6: compare with resume ---------- */

const CLAIM_STATUS = {
  supported: { label: "Supported", className: "badge-verified" },
  partly_supported: { label: "Partly supported", className: "badge-needs_review" },
  no_evidence: { label: "No evidence in these logs", className: "badge-neutral" },
  not_covered: { label: "Not covered by Sentinel's logs", className: "badge-not_covered" },
};

function levelLabel(level) {
  const labels = {
    beginner: "Beginner",
    intermediate: "Intermediate",
    advanced: "Advanced",
    unspecified: "Not stated",
  };
  return labels[level] || level || "—";
}

function resetClaimSection() {
  toggle("step-claims", false);
  if ($("claim-result")) $("claim-result").hidden = true;
  clearError("claim-error");
  if ($("claim-status")) $("claim-status").textContent = "";
  if ($("claim-file")) $("claim-file").value = "";
  if ($("claim-file-name")) $("claim-file-name").textContent = "";
  if ($("claim-text")) $("claim-text").value = "";
}

async function loadClaimSamples() {
  try {
    const data = await api("/api/claims/samples");
    state.claimSamples = Array.isArray(data.samples) ? data.samples : [];
  } catch {
    state.claimSamples = [];
  }
  const select = $("sample-resume");
  const button = $("use-sample-resume");
  if (!select || !button) return;
  select.textContent = "";
  if (!state.claimSamples.length) {
    select.appendChild(h("option", { value: "", text: "Samples unavailable" }));
    button.disabled = true;
    return;
  }
  button.disabled = false;
  for (const sample of state.claimSamples) {
    select.appendChild(
      h("option", { value: sample.id, text: sample.title || sample.id }),
    );
  }
}

function useSampleResume() {
  clearError("claim-error");
  const select = $("sample-resume");
  const sample = state.claimSamples.find((item) => item.id === select.value);
  if (!sample) {
    showError("claim-error", "No sample resume is available right now.");
    return;
  }
  const fileInput = $("claim-file");
  if (fileInput) fileInput.value = "";
  $("claim-file-name").textContent = "";
  $("claim-text").value = sample.text;
  $("claim-status").textContent = `Loaded “${sample.title || sample.id}”. Press “Check claims”.`;
  $("claim-text").focus();
}

function claimFileChanged() {
  clearError("claim-error");
  const input = $("claim-file");
  const file = input.files && input.files[0];
  $("claim-file-name").textContent = file ? `Selected: ${file.name}` : "";
  if (file) $("claim-status").textContent = "";
}

function renderClaimResult(body) {
  const counts = body.counts || {};
  const claims = Array.isArray(body.claims) ? body.claims : [];
  const total = claims.length;
  const summary = $("claim-summary");
  summary.textContent = "";
  summary.append(
    h(
      "p",
      {},
      h("strong", { text: `${total} skill claim${total === 1 ? "" : "s"} compared.` }),
      ` ${counts.supported || 0} supported · ${counts.partly_supported || 0} partly supported · ` +
        `${counts.no_evidence || 0} no evidence in these logs · ${counts.not_covered || 0} not covered by Sentinel's logs.`,
    ),
  );
  $("claim-note").textContent = body.note || "";

  const rows = $("claim-rows");
  rows.textContent = "";
  for (const claim of claims) {
    const info = CLAIM_STATUS[claim.status] || {
      label: claim.status || "Unknown",
      className: "badge-neutral",
    };
    const quoteCell = h("td", {});
    if (claim.quote) {
      quoteCell.appendChild(
        h(
          "details",
          { class: "claim-quote" },
          h("summary", { text: "Show quote" }),
          h("p", { text: claim.quote }),
        ),
      );
    } else {
      quoteCell.textContent = "—";
    }
    rows.appendChild(
      h(
        "tr",
        {},
        h("td", {}, h("strong", { text: claim.skill || "" })),
        h("td", { text: levelLabel(claim.stated_level) }),
        h("td", { text: claim.evidence_level ? levelLabel(claim.evidence_level) : "—" }),
        h("td", { text: String(Number(claim.events) || 0) }),
        h("td", {}, h("span", { class: `badge ${info.className}`, text: info.label })),
        quoteCell,
      ),
    );
  }
  toggle("claim-empty", claims.length === 0);
  toggle("claim-table-wrap", claims.length > 0);
  $("claim-result").hidden = false;
  toggle("step-claims", true);
  setStep(6);
}

async function runClaimCheck(event) {
  clearError("claim-error");
  if (!state.validationId) {
    showError("claim-error", "Run a check first so there is verified work to compare with.");
    return;
  }
  const fileInput = $("claim-file");
  const file = fileInput.files && fileInput.files[0];
  const text = $("claim-text").value;
  if (!file && !text.trim()) {
    showError("claim-error", "Choose a resume file or paste resume text first.");
    return;
  }
  const button = event && event.currentTarget ? event.currentTarget : $("check-claims");
  $("claim-status").textContent = "Reading the resume and comparing claims…";
  $("claim-result").hidden = true;
  await busy(button, "Checking claims…", async () => {
    try {
      let body;
      if (file) {
        const form = new FormData();
        form.append("validation_id", state.validationId);
        form.append("file", file, file.name);
        body = await api("/api/claims/check", { method: "POST", body: form });
      } else {
        body = await api("/api/claims/check", {
          method: "POST",
          body: JSON.stringify({ validation_id: state.validationId, text }),
        });
      }
      renderClaimResult(body);
      $("claim-status").textContent = "";
      scrollToSection("step-claims");
    } catch (error) {
      $("claim-status").textContent = "";
      showError("claim-error", `Could not check the claims — ${error.message}`);
    }
  });
}

/* ---------- restore from URL query ---------- */

async function restoreFromUrl() {
  const params = new URLSearchParams(window.location.search);
  const userId = params.get("user");
  const consentId = params.get("consent");
  const validationId = params.get("validation");
  const recordId = params.get("record");
  const presentationId = params.get("presentation");
  if (!userId && !consentId && !validationId && !recordId) return;

  if (userId) {
    state.userId = userId;
    try {
      await loadSessions();
      toggle("step-consent", true);
    } catch (error) {
      showError("data-error", `Could not reload worker sessions — ${error.message}`);
      return;
    }
  }
  if (consentId) {
    state.consentId = consentId;
    const box = $("consent-result");
    box.textContent = "";
    box.append(h("p", { class: "muted", text: "Consent already recorded. The check below uses only those sessions." }));
    box.hidden = false;
    toggle("step-check", true);
    setStep(3);
  }
  if (validationId) {
    state.validationId = validationId;
    toggle("step-check", true);
    toggle("step-result", true);
    $("result-loading").hidden = false;
    try {
      const detail = await loadValidationDetail(validationId);
      if (!consentId) state.consentId = detail.consent_id;
      syncUrl();
    } catch (error) {
      $("result-loading").hidden = true;
      showError("result-error", `Could not load the saved result — ${error.message}`);
    }
  }

  if (recordId) {
    try {
      const record = await api(`/api/records/${encodeURIComponent(recordId)}`);
      state.record = record;
      state.hideable = record.hideable_fields || [];
      if (!state.validationId && record.validation_id) {
        try {
          await loadValidationDetail(record.validation_id);
        } catch {
          /* record can still render without the result details */
        }
      }
      if (!state.validationStatus) state.validationStatus = record.status || "verified";
      toggle("step-share", true);
      renderRecord(record, true);
      toggle("record-actions", true);
      toggle("share-controls", true);
      toggle("revoke-box", true);
      await loadSummary();
    } catch (error) {
      toggle("step-share", true);
      showError("share-error", `Could not load the saved record — ${error.message}`);
    }
  }

  if (presentationId && state.record) {
    try {
      const body = await api(`/api/presentations/${encodeURIComponent(presentationId)}`);
      const binding = body.binding || {};
      const expiresAt =
        typeof binding.exp === "number" ? new Date(binding.exp * 1000).toISOString() : null;
      const fields = Array.isArray(body.disclosures)
        ? body.disclosures.map((item) => (Array.isArray(item) ? item[1] : null)).filter(Boolean)
        : [];
      state.presentation = {
        presentation_id: presentationId,
        record_id: state.record.record_id,
        audience: binding.aud || "the audience",
        fields,
        expires_at: expiresAt,
        verify_path: `/v/${presentationId}`,
      };
      renderPresentation(state.presentation);
      const link = `${window.location.origin}${state.presentation.verify_path}`;
      await renderCard(link);
    } catch (error) {
      toggle("step-share", true);
      showError("share-error", `Could not load the saved share link — ${error.message}`);
    }
  }
  syncUrl();
}

/* ---------- wire up ---------- */

function boot() {
  $("load-demo-scenarios").addEventListener("click", (event) =>
    loadDemoScenarios(event.currentTarget),
  );
  $("select-all-sessions").addEventListener("click", () => {
    document.querySelectorAll("#session-list input").forEach((node) => {
      node.checked = true;
    });
  });
  $("select-none-sessions").addEventListener("click", () => {
    document.querySelectorAll("#session-list input").forEach((node) => {
      node.checked = false;
    });
  });
  $("ttl-days").addEventListener("input", updateExpiryPreview);
  $("give-consent").addEventListener("click", giveConsent);
  $("run-validation").addEventListener("click", runValidation);
  $("issue-record").addEventListener("click", issueRecord);
  $("revoke-record").addEventListener("click", revokeRecord);
  $("summary-lang").addEventListener("change", loadSummary);
  $("create-presentation").addEventListener("click", createPresentation);
  $("claim-file").addEventListener("change", claimFileChanged);
  $("use-sample-resume").addEventListener("click", useSampleResume);
  $("check-claims").addEventListener("click", runClaimCheck);
  setStep(1);
  Promise.all([loadConfig(), loadPersonas(), loadClaimSamples()]).then(() =>
    restoreFromUrl(),
  );
}

document.addEventListener("DOMContentLoaded", boot);
