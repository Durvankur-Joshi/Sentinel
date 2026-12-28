/* Sentinel review console v1 — vanilla JS, no build step.
 * All server data is treated as untrusted text: it enters the page only through
 * textContent / DOM nodes created here, never through innerHTML. */

"use strict";

const state = {
  queueState: "pending",
  items: [],
  selectedValidationId: null,
  caseData: null,
  highlighted: null,
};

/* ---------- small DOM + format helpers ---------- */

function appendChildren(node, children) {
  for (const child of children) {
    if (child === null || child === undefined || child === false) continue;
    if (Array.isArray(child)) {
      appendChildren(node, child);
    } else if (child instanceof Node) {
      node.appendChild(child);
    } else {
      node.appendChild(document.createTextNode(String(child)));
    }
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
    } else if (value === true) {
      node.setAttribute(key, "");
    } else {
      node.setAttribute(key, String(value));
    }
  }
  appendChildren(node, children);
  return node;
}

const pad2 = (value) => String(value).padStart(2, "0");

function fmtBp(bp) {
  if (bp === null || bp === undefined) return "—";
  const value = Number(bp);
  return `${Math.floor(value / 100)}.${pad2(value % 100)}%`;
}

function fmtAge(seconds) {
  const s = Math.max(0, Number(seconds) || 0);
  if (s < 60) return "just now";
  if (s < 3600) return `${Math.floor(s / 60)}m ago`;
  if (s < 86400) return `${Math.floor(s / 3600)}h ${Math.floor((s % 3600) / 60)}m ago`;
  return `${Math.floor(s / 86400)}d ${Math.floor((s % 86400) / 3600)}h ago`;
}

function fmtDuration(seconds) {
  const s = Math.max(0, Math.round(Number(seconds) || 0));
  if (s < 60) return `${s}s`;
  if (s < 3600) return `${Math.floor(s / 60)}m ${pad2(s % 60)}s`;
  return `${Math.floor(s / 3600)}h ${pad2(Math.floor((s % 3600) / 60))}m`;
}

function clock(iso) {
  return typeof iso === "string" && iso.length >= 19 ? iso.slice(11, 19) : String(iso);
}

function dateTime(iso) {
  return typeof iso === "string" ? iso.replace("T", " ").replace("Z", " UTC") : String(iso);
}

async function api(path, options) {
  let response;
  try {
    response = await fetch(path, options || {});
  } catch (_err) {
    const error = new Error("Could not reach the server.");
    error.code = "network_error";
    throw error;
  }
  const text = await response.text();
  let payload = null;
  if (text) {
    try {
      payload = JSON.parse(text);
    } catch (_err) {
      payload = null;
    }
  }
  if (!response.ok) {
    const info = payload && payload.error ? payload.error : {};
    const error = new Error(info.message || response.statusText || "Request failed");
    error.code = info.code || `http_${response.status}`;
    error.status = response.status;
    throw error;
  }
  return payload;
}

/* ---------- queue ---------- */

async function loadQueue() {
  const queueError = document.getElementById("queue-error");
  queueError.hidden = true;
  try {
    const data = await api(`/api/review/queue?state=${encodeURIComponent(state.queueState)}`);
    document.getElementById("reviewer-name").textContent = data.reviewer;
    state.items = data.items;
    renderQueue(data);
  } catch (err) {
    queueError.textContent = `${err.code}: ${err.message}`;
    queueError.hidden = false;
  }
}

function queueCard(item) {
  const openLabel = item.state === "pending" ? "in queue" : item.state;
  const card = h(
    "button",
    {
      class: "queue-card",
      type: "button",
      dataset: { validationId: item.validation_id },
      onclick: () => selectCase(item.validation_id),
      title: `Open case ${item.validation_id}`,
    },
    h(
      "div",
      { class: "queue-card-top" },
      h("span", { class: "queue-name", text: item.display_name }),
      h("span", { class: `badge badge-${item.status}`, text: item.status }),
    ),
    h("div", {
      class: "queue-meta",
      text: `${item.user_id} · ${openLabel} · queued ${fmtAge(item.age_seconds)}`,
    }),
    h(
      "div",
      { class: "queue-tags" },
      h("span", { class: "mini-tag", text: `score ${fmtBp(item.score_bp)}` }),
      h("span", {
        class: "mini-tag",
        text: `${item.session_count} session${item.session_count === 1 ? "" : "s"}`,
      }),
      (item.findings || []).map((finding) =>
        h("span", {
          class: `mini-tag${finding.weight_bp >= 4000 ? " tag-warn" : ""}`,
          text: `${finding.rule_id} +${finding.weight_bp}`,
        }),
      ),
    ),
  );
  return card;
}

function renderQueue(data) {
  const list = document.getElementById("queue-list");
  list.replaceChildren();
  const empty = document.getElementById("queue-empty");
  const count = data.items.length;
  document.getElementById("queue-summary").textContent =
    `${count} case${count === 1 ? "" : "s"} · ${data.state}`;
  if (count === 0) {
    empty.hidden = false;
    return;
  }
  empty.hidden = true;
  for (const item of data.items) list.appendChild(queueCard(item));
  markSelectedCard();
}

function markSelectedCard() {
  document.querySelectorAll(".queue-card").forEach((card) => {
    const selected = card.dataset.validationId === state.selectedValidationId;
    card.classList.toggle("is-selected", selected);
    if (selected) card.setAttribute("aria-current", "true");
    else card.removeAttribute("aria-current");
  });
}

/* ---------- case view ---------- */

async function selectCase(validationId) {
  state.selectedValidationId = validationId;
  state.highlighted = null;
  markSelectedCard();
  const caseError = document.getElementById("case-error");
  caseError.hidden = true;
  document.getElementById("case-empty").hidden = true;
  document.getElementById("case").hidden = false;
  try {
    const data = await api(`/api/validations/${encodeURIComponent(validationId)}`);
    state.caseData = data;
    renderCase(data);
  } catch (err) {
    caseError.textContent = `${err.code}: ${err.message}`;
    caseError.hidden = false;
  }
}

function renderCase(data) {
  document.getElementById("case-title").textContent =
    `${data.display_name || "Unknown worker"} · ${data.user_id || "unknown user"}`;
  document.getElementById("case-meta").textContent =
    `validation ${data.validation_id} · consent ${data.consent_id} · rules ${data.rules_version} · created ${dateTime(data.created_at)}`;

  const statusBadge = document.getElementById("case-status");
  statusBadge.className = `badge badge-${data.status}`;
  statusBadge.textContent = data.status;

  document.getElementById("case-score").textContent = fmtBp(data.score_bp);
  document.getElementById("case-score-bp").textContent = `${data.score_bp} bp`;
  const score = data.score || {};
  const capped = score.llm_capped ? ", LLM capped" : "";
  document.getElementById("case-score-formula").textContent =
    `10000 − ${score.total_deduction_bp ?? 0} deduction (rules ${score.rule_deduction_bp ?? 0} + LLM ${score.llm_deduction_bp ?? 0}${capped})`;

  const reasons = document.getElementById("case-reasons");
  reasons.replaceChildren();
  const reasonLines = [];
  if (data.routed_status !== data.status) {
    reasonLines.push(
      `Routed to ${data.routed_status}; after human review the effective status is ${data.status}.`,
    );
  }
  for (const reason of data.route_reasons || []) reasonLines.push(reason);
  if (reasonLines.length === 0) {
    reasons.hidden = true;
  } else {
    reasons.hidden = false;
    reasons.appendChild(h("strong", { text: "Why this status" }));
    reasons.appendChild(h("ul", {}, reasonLines.map((text) => h("li", { text }))));
  }

  renderFindings(data);
  renderLlm(data);
  renderReview(data);
  renderSessions(data);
  renderExcerpts(data);
  renderRules(data);
}

function renderFindings(data) {
  const wrap = document.getElementById("findings");
  wrap.replaceChildren();
  if (!data.findings || data.findings.length === 0) {
    wrap.appendChild(
      h("div", { class: "notice", text: "No findings: no rule triggered on the consented sessions." }),
    );
    return;
  }
  for (const finding of data.findings) {
    const refs = finding.evidence_refs || [];
    const chips = refs.map((ref) =>
      h("button", {
        class: "evidence-chip",
        type: "button",
        dataset: { eventId: ref, evidence: "chip" },
        title: "Show this event in the timeline",
        text: ref,
        onclick: () => highlightEvent(ref),
      }),
    );
    const block = h(
      "article",
      { class: `finding severity-${finding.severity}` },
      h(
        "div",
        { class: "finding-head" },
        h("span", { class: "finding-title", text: `${finding.rule_id} · ${finding.title || ""}` }),
        h("span", { class: `severity-chip severity-${finding.severity}`, text: finding.severity }),
        h("span", { class: "finding-weight", text: `+${finding.weight_bp} bp deduction` }),
      ),
      h("p", { class: "finding-explanation", text: finding.explanation }),
    );
    if (chips.length > 0) {
      block.appendChild(
        h(
          "div",
          { class: "evidence-chips" },
          h("span", { class: "form-hint", text: "Evidence:" }),
          chips,
        ),
      );
    }
    wrap.appendChild(block);
  }
}

function renderLlm(data) {
  const wrap = document.getElementById("llm-body");
  wrap.replaceChildren();
  if (!data.llm) {
    wrap.appendChild(
      h(
        "div",
        { class: "notice" },
        h("strong", { text: "Not run." }),
        " ",
        data.llm_used
          ? "The LLM Reviewer was invoked but returned no usable result; the score and status above come from the deterministic rules only."
          : `The LLM Reviewer was not used (${String(data.llm_skipped || "not triggered")}). This case was decided by deterministic rules only. Advice can only add findings or force human review: high +1500 bp, medium +700 bp, low +0, capped at 3000 bp.`,
      ),
    );
    return;
  }
  const llm = data.llm;
  wrap.appendChild(
    h(
      "div",
      { class: "notice" },
      h("strong", { text: "Advice, not a verdict." }),
      " The score and status above were recomputed by code from every finding; the LLM can only add weight or force review.",
    ),
  );
  const summary = h("dl", { class: "review-summary" });
  if (llm.verdict) summary.append(h("dt", { text: "Verdict" }), h("dd", { text: llm.verdict }));
  if (llm.confidence_bp !== undefined && llm.confidence_bp !== null) {
    summary.append(
      h("dt", { text: "Confidence" }),
      h("dd", { text: `${fmtBp(llm.confidence_bp)} (${llm.confidence_bp} bp)` }),
    );
  }
  if (summary.childNodes.length > 0) wrap.appendChild(summary);
  for (const finding of llm.findings || []) {
    wrap.appendChild(
      h(
        "article",
        { class: `finding severity-${finding.severity}` },
        h(
          "div",
          { class: "finding-head" },
          h("span", { class: "finding-title", text: "LLM finding" }),
          h("span", { class: `severity-chip severity-${finding.severity}`, text: finding.severity }),
          h("span", {
            class: "finding-weight",
            text: finding.weight_bp !== undefined ? `+${finding.weight_bp} bp advice` : "advice",
          }),
        ),
        h("p", { class: "finding-explanation", text: finding.issue }),
      ),
    );
  }
}

function renderReview(data) {
  const wrap = document.getElementById("review-body");
  wrap.replaceChildren();
  const item = data.review_item;
  if (!item) {
    wrap.appendChild(
      h("div", {
        class: "notice",
        text: `This validation was routed to ${data.routed_status} and is not in the human review queue. Only needs_review cases can be approved or rejected.`,
      }),
    );
    return;
  }
  if (item.state === "pending") {
    const textarea = h("textarea", {
      id: "note-input",
      maxlength: "2000",
      placeholder: "Write why you are approving or rejecting this case (required).",
    });
    const formError = h("div", { class: "alert alert-error", id: "decision-error", hidden: true });
    const approve = h("button", {
      class: "btn btn-approve",
      id: "approve-btn",
      type: "button",
      disabled: true,
      text: "Approve → verified",
      onclick: () => submitDecision("approve"),
    });
    const reject = h("button", {
      class: "btn btn-reject",
      id: "reject-btn",
      type: "button",
      disabled: true,
      text: "Reject → flagged",
      onclick: () => submitDecision("reject"),
    });
    textarea.addEventListener("input", () => {
      const ready = textarea.value.trim().length > 0;
      approve.disabled = !ready;
      reject.disabled = !ready;
      if (ready) formError.hidden = true;
    });
    wrap.appendChild(
      h(
        "div",
        { class: "review-actions" },
        h("p", {
          class: "form-hint",
          text: "Reviewer: demo-reviewer · Approving sets the validation to verified and reviewed=true. Rejecting sets it to flagged. A note is mandatory.",
        }),
        h("label", { for: "note-input", text: "Decision note" }),
        textarea,
        formError,
        h("div", { class: "button-row" }, approve, reject),
      ),
    );
    return;
  }

  const summary = h("dl", { class: "review-summary" });
  summary.append(
    h(
      "dt",
      { text: "Decision" },
    ),
    h(
      "dd",
      {},
      h("span", { class: `badge badge-${item.state}`, text: item.state }),
      ` → validation is ${data.status}`,
    ),
    h("dt", { text: "Reviewer" }),
    h("dd", { text: item.reviewer || "—" }),
    h("dt", { text: "Decided at" }),
    h("dd", { text: item.decided_at ? dateTime(item.decided_at) : "—" }),
    h("dt", { text: "Note" }),
    h("dd", { text: item.note || "" }),
    h("dt", { text: "Reviewed flag" }),
    h("dd", { text: String(Boolean(data.reviewed)) }),
  );
  wrap.appendChild(summary);
}

async function submitDecision(decision) {
  if (!state.caseData || !state.caseData.review_item) return;
  const itemId = state.caseData.review_item.item_id;
  const textarea = document.getElementById("note-input");
  const formError = document.getElementById("decision-error");
  const note = textarea ? textarea.value.trim() : "";
  if (!note) {
    if (formError) {
      formError.textContent = "A note is required before approving or rejecting.";
      formError.hidden = false;
    }
    return;
  }
  const buttons = [document.getElementById("approve-btn"), document.getElementById("reject-btn")];
  for (const button of buttons) if (button) button.disabled = true;
  try {
    await api(`/api/review/${encodeURIComponent(itemId)}/decision`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ decision, note }),
    });
  } catch (err) {
    if (formError) {
      formError.textContent = `${err.code}: ${err.message}`;
      formError.hidden = false;
    }
    for (const button of buttons) if (button) button.disabled = false;
    return;
  }
  await loadQueue();
  await selectCase(state.selectedValidationId);
}

function renderRules(data) {
  const body = document.getElementById("rules-body");
  body.replaceChildren();
  for (const rule of data.rules || []) {
    const metrics = Object.entries(rule.metrics || {}).map(([key, value]) =>
      h("span", { class: "metric" }, h("b", { text: key }), `=${value}`),
    );
    body.appendChild(
      h(
        "tr",
        {},
        h("td", { class: "rule-name", text: `${rule.rule_id} · ${rule.title}` }),
        h(
          "td",
          {},
          h("span", {
            class: rule.triggered ? "triggered-yes" : "triggered-no",
            text: rule.triggered ? "yes" : "no",
          }),
        ),
        h("td", { class: "mono", text: rule.triggered ? `+${rule.weight_bp} bp` : "0" }),
        h(
          "td",
          {},
          metrics.length > 0 ? metrics : h("span", { class: "muted", text: "—" }),
        ),
      ),
    );
  }
}

/* ---------- timeline + events ---------- */

function eventClass(event) {
  if (event.type === "session_start" || event.type === "session_end") return "ev-boundary";
  if (event.type === "idle") return "ev-idle";
  if (event.type === "workflow_built") return "ev-workflow";
  if (event.type === "problem_solved") return "ev-problem";
  return event.success === false ? "ev-fail" : "ev-success";
}

function eventTitle(event) {
  const success =
    event.success === null || event.success === undefined
      ? ""
      : event.success
        ? " · success"
        : " · not success";
  const artifact = event.artifact_chars ? ` · artifact ${event.artifact_chars} chars` : "";
  return `${event.event_id} · ${event.type} · start ${clock(event.started_at)} · ${fmtDuration(event.duration_s)} · difficulty ${event.difficulty}${success}${artifact}`;
}

function statPill(label, value, warn) {
  return h(
    "span",
    { class: `stat-pill${warn ? " stat-warn" : ""}` },
    `${label} `,
    h("b", { text: value }),
  );
}

function sessionCard(session) {
  const events = (session.events || []).slice().sort((a, b) => {
    const diff = Date.parse(a.started_at) - Date.parse(b.started_at);
    return diff !== 0 ? diff : a.seq - b.seq;
  });
  const t0 = Date.parse(session.start);
  const t1 = Date.parse(session.end);
  const spanMs = Math.max(1, t1 - t0);

  // Greedy lane packing so overlapping events (R3) do not hide each other.
  const laneEnds = [];
  const placed = events.map((event) => {
    const startMs = Date.parse(event.started_at);
    const endMs = Math.max(startMs + 1, Date.parse(event.ended_at));
    let lane = laneEnds.findIndex((end) => end <= startMs);
    if (lane === -1) {
      lane = laneEnds.length;
      laneEnds.push(endMs);
    } else {
      laneEnds[lane] = endMs;
    }
    return { event, startMs, endMs, lane };
  });
  const laneCount = Math.max(1, laneEnds.length);
  const trackHeight = laneCount * 16 + 10;
  const track = h("div", { class: "timeline", role: "img", "aria-label": `Timeline for session ${session.session_id}` });
  track.style.height = `${trackHeight}px`;
  for (const { event, startMs, endMs, lane } of placed) {
    const leftPct = Math.min(100, Math.max(0, ((startMs - t0) / spanMs) * 100));
    const rawWidthPct = ((endMs - startMs) / spanMs) * 100;
    const widthPct = Math.max(0.35, Math.min(100 - leftPct, rawWidthPct));
    const segment = h("div", {
      class: `timeline-event ${eventClass(event)}`,
      dataset: { eventId: event.event_id },
      title: eventTitle(event),
      onclick: () => highlightEvent(event.event_id),
    });
    segment.style.left = `${leftPct}%`;
    segment.style.width = `${widthPct}%`;
    segment.style.top = `${5 + lane * 16}px`;
    track.appendChild(segment);
  }

  const stats = h(
    "div",
    { class: "session-stats" },
    statPill("events", String(session.events_count)),
    statPill("completed", String(session.completed)),
    statPill("success", `${fmtBp(session.success_bp)} (${session.success}/${session.completed})`),
    statPill("idle", `${fmtBp(session.idle_share_bp)} (${fmtDuration(session.idle_s)})`),
    statPill("d1 share", `${fmtBp(session.d1_share_bp)} (${session.d1}/${session.completed})`),
    statPill(
      "overlap",
      `${fmtBp(session.overlap_share_bp)} (${fmtDuration(session.overlap_s)})`,
      session.overlap_share_bp > 500,
    ),
    statPill("max difficulty", String(session.max_difficulty)),
    statPill("work", fmtDuration(session.work_s)),
    statPill("artifacts", String(session.artifacts)),
    (session.skills || []).map((skill) => h("span", { class: "stat-pill", text: `skill: ${skill}` })),
  );

  const rows = placed.map(({ event }) =>
    h(
      "tr",
      {
        class: "event-row clickable",
        dataset: { eventId: event.event_id },
        onclick: () => highlightEvent(event.event_id),
      },
      h("td", { text: event.event_id }),
      h("td", { text: event.type }),
      h("td", { text: clock(event.started_at) }),
      h("td", { text: String(event.duration_s) }),
      h("td", { text: `d${event.difficulty}` }),
      h("td", {
        text: event.success === null || event.success === undefined ? "—" : event.success ? "yes" : "no",
      }),
      h("td", { text: event.actions === null || event.actions === undefined ? "—" : String(event.actions) }),
      h("td", { text: event.gap_cv_milli === null || event.gap_cv_milli === undefined ? "—" : String(event.gap_cv_milli) }),
      h("td", { text: String(event.artifact_chars) }),
      h("td", { text: (event.skill_tags || []).join(", ") }),
    ),
  );
  const table = h(
    "table",
    { class: "event-table" },
    h(
      "thead",
      {},
      h(
        "tr",
        {},
        ["Event id", "Type", "Start", "Dur (s)", "Diff", "Success", "Actions", "Gap CV", "Artifact chars", "Skills"].map((label) =>
          h("th", { text: label }),
        ),
      ),
    ),
    h("tbody", {}, rows),
  );
  const details = h(
    "details",
    { class: "event-details" },
    h("summary", { text: `Event table (${events.length} events)` }),
    h("div", { class: "table-wrap" }, table),
  );

  return h(
    "article",
    { class: "session-card" },
    h(
      "div",
      { class: "session-head" },
      h("span", { class: "session-id", text: session.session_id }),
      h("span", {
        class: "muted mono",
        text: `${dateTime(session.start)} → ${clock(session.end)} UTC · span ${fmtDuration(session.span_s)}`,
      }),
    ),
    stats,
    h("div", { class: "timeline-scroll" }, track, h(
      "div",
      { class: "timeline-axis" },
      h("span", { text: clock(session.start) }),
      h("span", { text: clock(session.end) }),
    )),
    details,
  );
}

function renderSessions(data) {
  const wrap = document.getElementById("sessions");
  wrap.replaceChildren();
  const sessions = data.sessions || [];
  if (sessions.length === 0) {
    wrap.appendChild(h("div", { class: "notice", text: "No sessions in this validation." }));
    return;
  }
  for (const session of sessions) wrap.appendChild(sessionCard(session));
}

/* ---------- excerpts ---------- */

function renderExcerpts(data) {
  const wrap = document.getElementById("excerpts");
  wrap.replaceChildren();
  const excerpts = data.artifact_excerpts || [];
  if (excerpts.length === 0) {
    wrap.appendChild(
      h("div", {
        class: "notice",
        text: "No artifact excerpts: no finding cites an artifact, or the cited events had no artifact text.",
      }),
    );
    return;
  }
  for (const excerpt of excerpts) {
    wrap.appendChild(
      h(
        "article",
        { class: "excerpt-card", dataset: { eventId: excerpt.event_id } },
        h(
          "div",
          { class: "excerpt-head" },
          h("span", { class: "excerpt-id", text: excerpt.event_id }),
          excerpt.artifact_sha
            ? h("span", { class: "excerpt-sha", text: `sha256 ${excerpt.artifact_sha.slice(0, 16)}…` })
            : null,
          h("button", {
            class: "evidence-chip",
            type: "button",
            text: "Show in timeline",
            title: "Jump to this event on the timeline",
            onclick: () => highlightEvent(excerpt.event_id),
          }),
          h("span", {
            class: "tag",
            text: excerpt.truncated ? "first 500 characters" : "full text",
          }),
        ),
        h("pre", { class: "excerpt-text", text: excerpt.text }),
      ),
    );
  }
}

/* ---------- evidence highlight ---------- */

function highlightEvent(eventId) {
  if (!eventId) return;
  state.highlighted = eventId;
  let firstTimeline = null;
  document.querySelectorAll(".timeline-event, .event-row, .excerpt-card").forEach((node) => {
    const match = node.dataset.eventId === eventId;
    node.classList.toggle("is-highlighted", match);
    if (!match) return;
    if (node.classList.contains("timeline-event") && !firstTimeline) firstTimeline = node;
    if (node.classList.contains("event-row")) {
      const details = node.closest("details");
      if (details) details.open = true;
    }
  });
  document.querySelectorAll(".evidence-chip[data-evidence='chip']").forEach((chip) => {
    chip.classList.toggle("is-active", chip.dataset.eventId === eventId);
  });
  if (firstTimeline) {
    firstTimeline.scrollIntoView({ behavior: "smooth", block: "center" });
    return;
  }
  const excerpt = Array.from(document.querySelectorAll(".excerpt-card")).find(
    (node) => node.dataset.eventId === eventId,
  );
  if (excerpt) excerpt.scrollIntoView({ behavior: "smooth", block: "nearest" });
}

/* ---------- boot ---------- */

document.addEventListener("DOMContentLoaded", () => {
  document.querySelectorAll("#queue-tabs .tab").forEach((tab) => {
    tab.addEventListener("click", () => {
      state.queueState = tab.dataset.state;
      document.querySelectorAll("#queue-tabs .tab").forEach((other) => {
        const active = other === tab;
        other.classList.toggle("is-active", active);
        other.setAttribute("aria-selected", active ? "true" : "false");
      });
      loadQueue();
    });
  });
  document.getElementById("refresh-queue").addEventListener("click", async () => {
    await loadQueue();
    if (state.selectedValidationId) await selectCase(state.selectedValidationId);
  });
  loadQueue();
});
