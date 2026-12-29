/* Sentinel verifier page (/v/{id}) — vanilla JS + WebCrypto, no build step.
 *
 * All checks run in the browser: the issuer's public key comes from
 * /.well-known/issuer.json, the revocation list from /api/revocations, and
 * the presentation from /api/presentations/{id}. The server is never asked
 * "is this valid?" — the verdict is recomputed here from the body alone.
 * All untrusted text enters the page only through textContent / DOM nodes.
 */

"use strict";

const encoder = new TextEncoder();

/* ---------- DOM helpers (same pattern as app.js) ---------- */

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
    else if (value === true) node.setAttribute(key, "");
    else node.setAttribute(key, String(value));
  }
  appendChildren(node, children);
  return node;
}

const $ = (id) => document.getElementById(id);

/* ---------- encoding + crypto helpers ---------- */

const canon = (value) => window.SentinelCanon.canon(value);

function b64uEncode(bytes) {
  let binary = "";
  const view = new Uint8Array(bytes);
  for (let i = 0; i < view.length; i += 1) binary += String.fromCharCode(view[i]);
  return btoa(binary).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "");
}

function b64uDecode(text) {
  if (typeof text !== "string" || !/^[A-Za-z0-9_-]*$/.test(text) || text.length % 4 === 1) {
    throw new Error("invalid base64url");
  }
  const padded = text.replace(/-/g, "+").replace(/_/g, "/") + "=".repeat((4 - (text.length % 4)) % 4);
  const binary = atob(padded);
  const out = new Uint8Array(binary.length);
  for (let i = 0; i < binary.length; i += 1) out[i] = binary.charCodeAt(i);
  return out;
}

async function sha256B64u(bytes) {
  const digest = await crypto.subtle.digest("SHA-256", bytes);
  return b64uEncode(digest);
}

async function sha256Hex(bytes) {
  const digest = new Uint8Array(await crypto.subtle.digest("SHA-256", bytes));
  return Array.from(digest, (b) => b.toString(16).padStart(2, "0")).join("");
}

async function digestOfDisclosure(disclosure) {
  return sha256B64u(encoder.encode(canon(disclosure)));
}

async function digestOfDisclosures(disclosures) {
  return sha256B64u(encoder.encode(canon(disclosures)));
}

async function importJwk(jwk) {
  if (!jwk || jwk.kty !== "EC" || jwk.crv !== "P-256") throw new Error("not a P-256 JWK");
  return crypto.subtle.importKey(
    "jwk",
    { kty: jwk.kty, crv: jwk.crv, x: jwk.x, y: jwk.y },
    { name: "ECDSA", namedCurve: "P-256" },
    false,
    ["verify"],
  );
}

async function verifyEs256(jwk, message, signatureB64u) {
  try {
    const key = await importJwk(jwk);
    const raw = b64uDecode(signatureB64u);
    if (raw.length !== 64) return false;
    return await crypto.subtle.verify(
      { name: "ECDSA", hash: "SHA-256" },
      key,
      raw,
      encoder.encode(message),
    );
  } catch {
    return false;
  }
}

function parseTsSeconds(iso) {
  if (typeof iso !== "string" || !/^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$/.test(iso)) return null;
  const ms = Date.parse(iso);
  return Number.isFinite(ms) ? Math.floor(ms / 1000) : null;
}

function pct(bp) {
  const value = Number(bp);
  if (!Number.isFinite(value)) return "—";
  return `${Math.floor(value / 100)}.${String(value % 100).padStart(2, "0")}%`;
}

function prettyTime(iso) {
  const ms = Date.parse(iso);
  return Number.isFinite(ms) ? new Date(ms).toLocaleString() : String(iso);
}

/* ---------- fetch helpers ---------- */

async function fetchJson(path) {
  let response;
  try {
    response = await fetch(path);
  } catch {
    const error = new Error("Could not reach the server.");
    error.status = 0;
    throw error;
  }
  let body = null;
  try {
    body = await response.json();
  } catch {
    body = null;
  }
  if (!response.ok) {
    const info = body && body.error ? body.error : {};
    const error = new Error(info.message || `HTTP ${response.status}`);
    error.code = info.code || null;
    error.status = response.status;
    throw error;
  }
  return body;
}

/* ---------- the checks (mirror of sentinel/verifier.py) ---------- */

async function runChecks(body, issuerDoc, revocations, nowSeconds) {
  const steps = [];
  const record = body && body.record;
  const payload = record && record.payload;
  const signature = record && record.signature;
  const disclosures = body && body.disclosures;
  const binding = body && body.binding;
  if (
    !record ||
    typeof record !== "object" ||
    !payload ||
    typeof payload !== "object" ||
    typeof signature !== "string" ||
    !Array.isArray(disclosures) ||
    !binding ||
    typeof binding !== "object"
  ) {
    return {
      steps: [{ name: "shape", ok: false, detail: "presentation is malformed" }],
      valid: false,
      revealed: {},
      hiddenCount: 0,
      issuerKeysError: null,
      revocationsError: null,
      issuerJwk: null,
    };
  }

  const revealed = {};
  for (const disclosure of disclosures) {
    if (Array.isArray(disclosure) && disclosure.length === 3 && typeof disclosure[1] === "string") {
      revealed[disclosure[1]] = disclosure[2];
    }
  }
  const sd = Array.isArray(payload._sd) ? payload._sd : [];
  const hiddenCount = Math.max(0, sd.length - disclosures.length);
  const recordId = String(payload.record_id);

  // Step 1: issuer key found by kid.
  const keys = new Map();
  for (const entry of (issuerDoc && issuerDoc.keys) || []) {
    if (entry && typeof entry.kid === "string" && entry.jwk) keys.set(entry.kid, entry.jwk);
  }
  const jwk = payload.kid !== undefined ? keys.get(String(payload.kid)) : undefined;
  const issuerKeysError = jwk ? null : "Unknown issuer";
  steps.push({
    name: "issuer_key",
    ok: Boolean(jwk),
    detail: jwk ? `issuer key ${payload.kid} found` : "Unknown issuer",
  });

  // Step 2: issuer signature over the canonical payload.
  let signatureOk = false;
  if (jwk) signatureOk = await verifyEs256(jwk, canon(payload), signature);
  steps.push({
    name: "issuer_signature",
    ok: signatureOk,
    detail: signatureOk
      ? "signature by the issuer matches this payload"
      : "Record has been edited or is not from this issuer",
  });

  // Step 3: record expiry and the off-chain revocation list.
  const expiresSeconds = parseTsSeconds(payload.expires_at);
  const expired = expiresSeconds === null || expiresSeconds <= nowSeconds;
  steps.push({
    name: "record_expiry",
    ok: !expired,
    detail: expired ? "record has expired" : "record is within its lifetime",
  });

  let revocationsError = null;
  let revokedIds = new Set();
  if (revocations && Array.isArray(revocations.revocations)) {
    revokedIds = new Set(revocations.revocations.map((row) => row && row.record_id));
  } else {
    revocationsError = "revocation list unavailable";
  }
  const isRevoked = revokedIds.has(recordId);
  steps.push({
    name: "revocation",
    ok: revocationsError === null && !isRevoked,
    detail:
      revocationsError !== null
        ? "revocation list unavailable"
        : isRevoked
          ? "record has been revoked"
          : "record is not revoked",
  });

  // Step 4: every revealed disclosure's digest is in the signed _sd.
  const badDigests = [];
  for (const disclosure of disclosures) {
    if (Array.isArray(disclosure) && disclosure.length === 3) {
      const digest = await digestOfDisclosure(disclosure);
      if (!sd.includes(digest)) badDigests.push(String(disclosure[1]));
    }
  }
  steps.push({
    name: "disclosures",
    ok: badDigests.length === 0,
    detail:
      badDigests.length === 0
        ? "each revealed value matches a digest in the signed record"
        : `Revealed value does not match the record: ${badDigests.join(", ")}`,
  });

  // Step 5: holder binding - audience, time window, sdh and holder signature.
  let bindingOk = false;
  let bindingDetail = "presentation binding is incomplete or malformed";
  const bindingShapeOk =
    typeof binding.aud === "string" &&
    typeof binding.nonce === "string" &&
    typeof binding.sdh === "string" &&
    typeof binding.sig === "string" &&
    Number.isInteger(binding.iat) &&
    Number.isInteger(binding.exp) &&
    typeof binding.record_id === "string";
  if (bindingShapeOk) {
    if (binding.record_id !== recordId) {
      bindingDetail = "binding names a different record";
    } else if (binding.iat > nowSeconds || binding.exp < nowSeconds) {
      bindingDetail = "presentation is outside its time window (expired or not yet valid)";
    } else if (binding.sdh !== (await digestOfDisclosures(disclosures))) {
      bindingDetail = "disclosure digest hash does not match the disclosures";
    } else {
      const message = canon({
        aud: binding.aud,
        exp: binding.exp,
        iat: binding.iat,
        nonce: binding.nonce,
        record_id: binding.record_id,
        sdh: binding.sdh,
      });
      bindingOk = payload.cnf ? await verifyEs256(payload.cnf, message, binding.sig) : false;
      if (!bindingOk) bindingDetail = "holder signature does not match this binding";
    }
  }
  steps.push({
    name: "holder_binding",
    ok: bindingOk,
    detail: bindingOk
      ? `created by the holder for "${binding.aud}", inside its time window`
      : bindingDetail,
  });

  const valid = steps.every((step) => step.ok);
  return {
    steps,
    valid,
    revealed,
    hiddenCount,
    issuerKeysError,
    revocationsError,
    issuerJwk: jwk || null,
  };
}

/* ---------- rendering (E5: verdict, six checks, shared, proves, details) ---------- */

const STEP_LABELS = {
  shape: "Presentation format",
  issuer_key: "Issuer key",
  issuer_signature: "Signature",
  record_expiry: "Record expiry",
  revocation: "Revocation list",
  disclosures: "Selective disclosure",
  holder_binding: "Holder binding",
};

const FIELD_LABELS = {
  name: "Name",
  college: "College",
  skills: "Skills",
  stats: "Stats",
  summary_en: "Summary (English)",
  "summary_hi|mr": "Summary (Hindi / Marathi)",
  limitations: "Limitations",
};

function copyWrap(value, options) {
  const opts = options || {};
  if (window.SentinelUI && typeof window.SentinelUI.copyWrap === "function") {
    return window.SentinelUI.copyWrap(value, opts);
  }
  const span = h("span", { class: "mono hash", title: String(value ?? "") }, String(value ?? ""));
  return span;
}

function renderRevealedField(name, value) {
  const block = h("div", { class: "revealed-field" });
  block.appendChild(h("h4", { text: FIELD_LABELS[name] || name }));
  if (name === "skills" && Array.isArray(value)) {
    if (!value.length) {
      block.appendChild(h("p", { class: "muted", text: "No completed skill events." }));
    }
    const list = h("ul", { class: "plain-list" });
    for (const skill of value) {
      if (!skill || typeof skill !== "object") continue;
      list.appendChild(
        h("li", {},
          h("strong", { text: String(skill.tag) }),
          ` — level ${skill.level} · ${skill.events} events · ${pct(skill.success_bp)} success`
        )
      );
    }
    block.appendChild(list);
  } else if (name === "stats" && value && typeof value === "object") {
    const grid = h("dl", { class: "stat-grid" });
    const entries = [
      ["Sessions", value.sessions],
      ["Events", value.events],
      ["Completed", value.completed],
      ["Success rate", pct(value.success_bp)],
      ["Work logged", `${value.work_hours} h`],
      ["Artifacts", value.artifacts],
    ];
    for (const [label, shown] of entries) {
      grid.append(h("dt", { text: label }), h("dd", { text: String(shown) }));
    }
    block.appendChild(grid);
  } else if (name === "summary_hi|mr" && value && typeof value === "object") {
    for (const [code, label] of [["hi", "हिंदी"], ["mr", "मराठी"]]) {
      if (typeof value[code] === "string" && value[code]) {
        const paragraph = h("p", {});
        paragraph.append(h("strong", { text: `${label}: ` }), value[code]);
        block.appendChild(paragraph);
      }
    }
  } else if (name === "limitations" && value && typeof value === "object") {
    for (const [code, label] of [["en", "English"], ["hi", "हिंदी"], ["mr", "मराठी"]]) {
      if (typeof value[code] === "string" && value[code]) {
        const paragraph = h("p", {});
        paragraph.append(h("strong", { text: `${label}: ` }), value[code]);
        block.appendChild(paragraph);
      }
    }
  } else if (typeof value === "string" || typeof value === "number") {
    block.appendChild(h("p", { text: String(value) }));
  } else {
    block.appendChild(h("pre", { class: "mono json-block", text: JSON.stringify(value, null, 2) }));
  }
  return block;
}

function stepFor(result, name) {
  return (result.steps || []).find((step) => step.name === name) || null;
}

function stepOk(result, name) {
  const step = stepFor(result, name);
  return Boolean(step && step.ok);
}

function failureHeadline(result, chainRow) {
  if (chainRow && chainRow.state === "revoked") {
    return "Revoked on-chain: this record has been revoked.";
  }
  const priority = [
    "shape",
    "issuer_key",
    "issuer_signature",
    "record_expiry",
    "revocation",
    "disclosures",
    "holder_binding",
  ];
  for (const name of priority) {
    const step = stepFor(result, name);
    if (!step || step.ok) continue;
    if (name === "shape") {
      return "Malformed presentation: this is not a valid Sentinel record.";
    }
    if (name === "issuer_key") {
      return "Unknown issuer: the signing key is not published by Sentinel.";
    }
    if (name === "issuer_signature") {
      return "Edited after issue: the signature does not match this record.";
    }
    if (name === "record_expiry") {
      return "Expired record: this record is past its expiry date.";
    }
    if (name === "revocation") {
      return "Revoked: this record is on the issuer's revocation list.";
    }
    if (name === "disclosures") {
      return "Edited disclosure: a revealed value does not match the signed record.";
    }
    if (name === "holder_binding") {
      const detail = String(step.detail || "");
      if (detail.includes("time window")) {
        return "Expired link: this presentation is outside its time window.";
      }
      if (detail.includes("audience")) {
        return "Wrong audience: this link is not valid for this audience.";
      }
      if (detail.includes("different record")) {
        return "Wrong record: the holder binding names a different record.";
      }
      if (detail.includes("digest") || detail.includes("disclosure")) {
        return "Altered disclosure: the revealed fields changed after holder binding.";
      }
      return "Holder binding failed: this link was not created by the record holder.";
    }
    return step.detail || "At least one check failed.";
  }
  return "Do not trust this presentation as shown.";
}

function buildCheckRows(body, result, chainRow) {
  const payload = body.record.payload;
  const binding = body.binding;
  const rows = [];
  const stateFromOk = (ok) => (ok ? "pass" : "fail");

  const issuerStep = stepFor(result, "issuer_key");
  const issuerOk = Boolean(issuerStep && issuerStep.ok);
  rows.push({
    key: "issuer_key",
    label: "Issuer key",
    state: stateFromOk(issuerOk),
    sentence: issuerOk
      ? `The signing key ${String(payload.kid || "named in this record")} is published by Sentinel.`
      : "This signing key is not published by Sentinel, so the issuer cannot be confirmed.",
  });

  const sigStep = stepFor(result, "issuer_signature");
  const sigOk = Boolean(sigStep && sigStep.ok);
  rows.push({
    key: "issuer_signature",
    label: "Signature",
    state: stateFromOk(sigOk),
    sentence: sigOk
      ? "The signature matches the record exactly, so it was not edited after issue."
      : "The signature does not match the record: it was edited after issue or is not from Sentinel.",
  });

  const expiryStep = stepFor(result, "record_expiry");
  const revStep = stepFor(result, "revocation");
  let expiryState = "pass";
  let expirySentence = "The record is within its lifetime and is not on the issuer's revocation list.";
  if (expiryStep && !expiryStep.ok) {
    expiryState = "fail";
    expirySentence = "This record is past its expiry date and should no longer be used.";
  } else if (result.revocationsError || (revStep && String(revStep.detail || "").includes("unavailable"))) {
    expiryState = "unavailable";
    expirySentence = "The revocation list could not be loaded, so revocation cannot be ruled out.";
  } else if (revStep && !revStep.ok) {
    expiryState = "fail";
    expirySentence = "This record has been revoked by the issuer.";
  }
  rows.push({
    key: "expiry_revocation",
    label: "Expiry & revocation",
    state: expiryState,
    sentence: expirySentence,
  });

  const disclosureStep = stepFor(result, "disclosures");
  const disclosureOk = Boolean(disclosureStep && disclosureStep.ok);
  rows.push({
    key: "disclosures",
    label: "Disclosures",
    state: stateFromOk(disclosureOk),
    sentence: disclosureOk
      ? "Every revealed value matches a hash in the signed record; hidden values were never sent."
      : "At least one revealed value does not match the signed record (edited disclosure).",
  });

  const bindingStep = stepFor(result, "holder_binding");
  const bindingOk = Boolean(bindingStep && bindingStep.ok);
  let bindingSentence = `The holder created this link for "${binding.aud}" and it is inside its time window.`;
  if (!bindingOk) {
    const detail = String((bindingStep && bindingStep.detail) || "");
    if (detail.includes("time window")) {
      bindingSentence = "This presentation link is outside its time window (expired or not yet valid).";
    } else if (detail.includes("audience")) {
      bindingSentence = "This link was not created for this audience (wrong audience or tampered link).";
    } else if (detail.includes("different record")) {
      bindingSentence = "The holder binding names a different record.";
    } else if (detail.includes("digest") || detail.includes("disclosure")) {
      bindingSentence = "The revealed fields changed after the holder signed this link.";
    } else if (detail.includes("holder signature")) {
      bindingSentence = "The holder signature does not match this link — wrong audience or tampered copy.";
    } else {
      bindingSentence = "This link is not bound to the record holder for this audience.";
    }
  }
  rows.push({
    key: "holder_binding",
    label: "Holder binding",
    state: stateFromOk(bindingOk),
    sentence: bindingSentence,
  });

  let chainState = "unavailable";
  let chainSentence = `${chainRow.title}. ${chainRow.detail}`;
  if (chainRow.state === "anchored") {
    chainState = "pass";
    chainSentence = `Anchored on-chain: ${chainRow.detail}`;
  } else if (chainRow.state === "revoked") {
    chainState = "fail";
    chainSentence = `Revoked on-chain: ${chainRow.detail}`;
  } else if (chainRow.state === "not_anchored") {
    chainState = "unavailable";
    chainSentence = `${chainRow.title}: ${chainRow.detail}`;
  } else {
    chainState = "unavailable";
    chainSentence = `${chainRow.title}: ${chainRow.detail}`;
  }
  rows.push({
    key: "on_chain",
    label: `On-chain anchor — ${chainRow.title}`,
    state: chainState,
    sentence: chainSentence,
  });
  return rows;
}

const CHECK_ICON = { pass: "✓", fail: "✕", unavailable: "!" };
const CHECK_WORD = { pass: "Pass", fail: "Fail", unavailable: "Unavailable" };
const CHECK_CLASS = { pass: "check-ok", fail: "check-fail", unavailable: "check-warn" };

function renderChecks(body, result, chainRow) {
  const list = $("check-list");
  list.textContent = "";
  const rows = buildCheckRows(body, result, chainRow);
  let passed = 0;
  for (const row of rows) {
    if (row.state === "pass") passed += 1;
    const li = h(
      "li",
      {
        class: `check-row ${CHECK_CLASS[row.state]}`,
        dataset: { check: row.key, state: row.state },
      },
      h("span", { class: "check-mark", "aria-hidden": "true", text: CHECK_ICON[row.state] }),
      h(
        "div",
        { class: "check-copy" },
        h(
          "div",
          { class: "check-heading" },
          h("strong", { text: row.label }),
          h("span", { class: "check-state", text: CHECK_WORD[row.state] }),
        ),
        h("p", { text: row.sentence }),
      ),
    );
    if (row.key === "on_chain") li.id = "chain-row";
    list.appendChild(li);
  }
  const summary = $("checks-summary");
  summary.textContent = `${passed} of ${rows.length} checks passed`;
  summary.classList.toggle("pill-on", passed === rows.length);
}

function renderProves(payload, binding, recordId, chainRow, result) {
  const yes = $("proves-list");
  const no = $("does-not-prove-list");
  yes.textContent = "";
  no.textContent = "";

  const yesItems = [];
  if (stepOk(result, "issuer_key") && stepOk(result, "issuer_signature")) {
    yesItems.push(
      `The record was signed by issuer "${payload.issuer}" with key ${payload.kid} and has not been edited since it was signed (record ${recordId}).`
    );
  }
  if (stepOk(result, "disclosures")) {
    yesItems.push(
      "Every value shown above is exactly the one the holder chose to reveal; every other field stays hidden and only a salted hash is inside the signed record."
    );
  }
  if (stepOk(result, "holder_binding")) {
    yesItems.push(
      `The holder controls the key named in the record and created this presentation for "${binding.aud}".`
    );
  }
  if (stepOk(result, "record_expiry") && stepOk(result, "revocation")) {
    yesItems.push(
      "The presentation is inside its time window, the record has not expired, and the live revocation list does not list this record."
    );
  }
  if (chainRow && chainRow.state === "anchored") {
    yesItems.push(
      "The 32-byte record hash existed in the public Sepolia registry contract at the shown block time and is not revoked on-chain. Only that hash is on-chain."
    );
  }
  if (yesItems.length === 0) {
    yesItems.push("None of the checks passed, so this page does not prove anything about this presentation.");
  }
  for (const text of yesItems) yes.appendChild(h("li", { text }));

  const noItems = [
    "It does not prove that the worker actually has the skill or authored the work. A signature and an on-chain anchor prove integrity, issuer and time — not skill or authorship.",
    "It does not prove the logs are authentic: the source log signer is simulated in this prototype.",
    "It does not prove the thresholds are universally fair: they were tuned on synthetic data.",
    "It does not prove what was hidden: hidden field values are never sent to you, so you cannot check them.",
    "It cannot stop an employer from copying what was shown; it only stops reuse for another audience or after expiry.",
    "Sepolia is a testnet: the anchor demonstrates the mechanism, not production-grade trust.",
  ];
  for (const text of noItems) no.appendChild(h("li", { text }));
}

function formatChainTime(seconds) {
  const number = Number(seconds);
  if (!Number.isFinite(number) || number <= 0) return "an unknown time";
  return new Date(number * 1000).toLocaleString();
}

async function issuerFingerprint(result) {
  if (!result.issuerJwk) return null;
  try {
    return await sha256Hex(encoder.encode(canon(result.issuerJwk)));
  } catch (_err) {
    return null;
  }
}

function metaValue(value) {
  if (value instanceof Node) return value;
  return document.createTextNode(String(value ?? "—"));
}

async function renderTechnical(body, result, chainRow, recordHash) {
  const meta = $("shared-meta");
  meta.textContent = "";
  const payload = body.record.payload;
  const binding = body.binding;
  const fingerprint = await issuerFingerprint(result);
  const normalizedHash = /^0x[0-9a-f]{64}$/i.test(String(chainRow.recordHash || ""))
    ? chainRow.recordHash
    : recordHash
      ? `0x${recordHash}`
      : "unavailable";
  const rows = [
    ["Record id", copyWrap(String(payload.record_id), { label: "record id" })],
    ["Record hash", copyWrap(normalizedHash, { label: "record hash" })],
    ["Issuer", copyWrap(String(payload.issuer || ""), { display: String(payload.issuer || "—"), label: "issuer" })],
    ["Issuer key id", copyWrap(String(payload.kid || ""), { label: "issuer key id" })],
    [
      "Issuer key fingerprint (SHA-256)",
      fingerprint
        ? copyWrap(fingerprint, { label: "issuer key fingerprint", display: `${fingerprint.slice(0, 16)}…` })
        : "Unavailable — issuer key was not loaded",
    ],
    ["Issued", prettyTime(payload.issued_at)],
    ["Record expires", prettyTime(payload.expires_at)],
    ["Presentation created", new Date(binding.iat * 1000).toLocaleString()],
    ["Presentation expires", new Date(binding.exp * 1000).toLocaleString()],
    ["Presentation nonce", copyWrap(String(binding.nonce || "—"), { label: "presentation nonce" })],
    ["Record signature", copyWrap(String(body.record.signature || "—"), { label: "record signature" })],
  ];
  for (const [label, value] of rows) {
    meta.append(h("dt", { text: label }), h("dd", {}, metaValue(value)));
  }

  const chainBox = $("technical-chain");
  chainBox.textContent = "";
  if (chainRow.contractAddress) {
    const line = h("p", {}, "Registry contract: ");
    line.appendChild(
      copyWrap(chainRow.contractAddress, {
        href: chainRow.contractUrl || null,
        label: "registry contract",
      })
    );
    chainBox.appendChild(line);
  }
  if (chainRow.issuer) {
    const line = h("p", {}, "Issuer address: ");
    line.appendChild(
      copyWrap(chainRow.issuer, { href: chainRow.issuerUrl || null, label: "issuer address" })
    );
    chainBox.appendChild(line);
  }
  if (chainRow.txHash) {
    const line = h("p", {}, "Anchor transaction: ");
    line.appendChild(
      copyWrap(chainRow.txHash, { href: chainRow.txUrl || null, label: "anchor transaction" })
    );
    chainBox.appendChild(line);
  }
  if (chainRow.timestamp) {
    chainBox.appendChild(h("p", { text: `Registry block time: ${formatChainTime(chainRow.timestamp)}` }));
  }
  if (chainRow.state === "not_anchored") {
    chainBox.appendChild(h("p", { class: "muted", text: "No anchor transaction: this record is not anchored on-chain." }));
  }
  if (chainRow.state === "unavailable") {
    chainBox.appendChild(h("p", { class: "muted", text: "On-chain anchor state could not be read; no anchor transaction is claimed." }));
  }
  chainBox.appendChild(
    h("p", { class: "muted", text: chainRow.testnetNote || "Sepolia is a testnet demo of the mechanism, not production-grade trust." })
  );
}

async function render(body, result, chainRow) {
  const malformed =
    !body ||
    !body.record ||
    typeof body.record !== "object" ||
    !body.record.payload ||
    typeof body.record.payload !== "object" ||
    !body.binding ||
    typeof body.binding !== "object" ||
    !Array.isArray(body.disclosures);
  if (malformed) {
    const verdict = $("verdict");
    verdict.className = "verdict verdict-bad";
    $("verdict-mark").textContent = "✕";
    $("verdict-eyebrow").textContent = "Verification failed";
    $("verdict-title").textContent = "This is not a well-formed presentation.";
    $("verdict-detail").textContent = "The server returned data that does not match the presentation format; nothing can be trusted.";
    $("verify-error").hidden = true;
    $("checks-section").hidden = true;
    $("shared-block").hidden = true;
    $("meaning-block").hidden = true;
    $("technical-block").hidden = true;
    return;
  }
  const payload = body.record.payload;
  const binding = body.binding;
  const recordId = String(payload.record_id);

  const verdict = $("verdict");
  const failureDetail = result.steps
    .filter((step) => !step.ok)
    .map((step) => `${STEP_LABELS[step.name] || step.name}: ${step.detail}`)
    .join(" · ");
  const verdictInfo =
    window.SentinelChain && typeof window.SentinelChain.combineVerdict === "function"
      ? window.SentinelChain.combineVerdict({
          signaturesValid: result.valid,
          failureDetail,
          chainRow,
        })
      : {
          tone: result.valid ? "amber" : "red",
          eyebrow: result.valid ? "Signed, chain not checked" : "Verification failed",
          title: result.valid
            ? "This record is signed, but its on-chain anchor was not checked."
            : "Do not trust this presentation as shown.",
          detail: result.valid
            ? "Signature checks passed in your browser. The chain helper did not load, so no anchor claim is made."
            : failureDetail,
        };
  let headline = verdictInfo.title;
  if (verdictInfo.tone === "green") {
    headline = "Verified: not edited, issued by Sentinel";
  } else if (verdictInfo.tone === "red") {
    headline = failureHeadline(result, chainRow);
  }
  const toneClass =
    { green: "verdict-ok", red: "verdict-bad", amber: "verdict-warn" }[verdictInfo.tone] ||
    "verdict-bad";
  verdict.className = `verdict ${toneClass}`;
  $("verdict-mark").textContent =
    verdictInfo.tone === "green" ? "✓" : verdictInfo.tone === "red" ? "✕" : "!";
  $("verdict-eyebrow").textContent = verdictInfo.eyebrow;
  $("verdict-title").textContent = headline;
  $("verdict-detail").textContent = verdictInfo.detail;

  const errorBox = $("verify-error");
  if (result.issuerKeysError) {
    errorBox.textContent = `Could not load issuer keys (${result.issuerKeysError}); issuer checks cannot pass.`;
    errorBox.hidden = false;
  } else if (result.revocationsError) {
    errorBox.textContent = "Could not load the revocation list; this presentation cannot pass the revocation check.";
    errorBox.hidden = false;
  } else {
    errorBox.hidden = true;
  }

  renderChecks(body, result, chainRow);

  $("shared-audience").textContent = `Prepared for "${binding.aud}". This presentation is bound to that audience and time window — it is not valid elsewhere or later.`;
  const fieldsBox = $("revealed-fields");
  fieldsBox.textContent = "";
  const revealedNames = Object.keys(result.revealed).sort();
  if (!revealedNames.length) {
    fieldsBox.appendChild(h("p", { class: "muted", text: "No fields were revealed." }));
  }
  for (const name of revealedNames) {
    fieldsBox.appendChild(renderRevealedField(name, result.revealed[name]));
  }
  $("hidden-count").textContent = result.hiddenCount === 0
    ? "No fields remain hidden: the holder revealed every hideable field."
    : `${result.hiddenCount} field${result.hiddenCount === 1 ? "" : "s"} remain hidden. Only salted hashes of hidden fields are in the signed record — their values were never sent to you.`;
  const hiddenRows = $("hidden-rows");
  hiddenRows.textContent = "";
  for (let index = 0; index < result.hiddenCount; index += 1) {
    hiddenRows.appendChild(
      h(
        "li",
        { class: "masked-row" },
        h("span", { text: `Hidden field ${index + 1}` }),
        h("span", { class: "mask", "aria-label": "hidden value", text: "••••••••••••" }),
      )
    );
  }

  renderProves(payload, binding, recordId, chainRow, result);
  const recordHash = await sha256Hex(
    encoder.encode(canon({ payload, signature: body.record.signature }))
  );
  await renderTechnical(body, result, chainRow, recordHash);
}

function showMissing(message) {
  $("verify-loading").hidden = true;
  $("verify-app").hidden = true;
  $("verify-missing").hidden = false;
  $("verify-missing-text").textContent = message;
}

async function boot() {
  const match = window.location.pathname.match(/^\/v\/([^/]+)\/?$/);
  const presentationId = match ? decodeURIComponent(match[1]) : null;
  if (!presentationId) {
    showMissing("This link does not name a presentation.");
    return;
  }
  if (!window.crypto || !window.crypto.subtle) {
    showMissing("This browser cannot verify signatures here. WebCrypto needs https:// or http://localhost.");
    return;
  }
  let body;
  try {
    body = await fetchJson(`/api/presentations/${encodeURIComponent(presentationId)}`);
  } catch (error) {
    if (error.status === 404) {
      showMissing("No such presentation. The link may be wrong or the presentation may have been removed.");
    } else {
      showMissing(`Could not load the presentation: ${error.message}`);
    }
    return;
  }

  const recordIdForFetch =
    body && body.record && body.record.payload ? body.record.payload.record_id : null;
  const recordMetaUrl = recordIdForFetch
    ? `/api/records/${encodeURIComponent(String(recordIdForFetch))}`
    : null;
  const [issuerSettled, revocationsSettled, configSettled, metadataSettled] =
    await Promise.allSettled([
      fetchJson("/.well-known/issuer.json"),
      fetchJson("/api/revocations"),
      fetchJson("/api/config/chain"),
      recordMetaUrl ? fetchJson(recordMetaUrl) : Promise.resolve(null),
    ]);
  const issuerDoc = issuerSettled.status === "fulfilled" ? issuerSettled.value : null;
  const revocations = revocationsSettled.status === "fulfilled" ? revocationsSettled.value : null;
  const config = configSettled.status === "fulfilled" ? configSettled.value : null;
  const metadata = metadataSettled.status === "fulfilled" ? metadataSettled.value : null;

  let result;
  try {
    result = await runChecks(body, issuerDoc, revocations, Math.floor(Date.now() / 1000));
  } catch (error) {
    showMissing(`Verification could not run: ${error.message || "malformed presentation"}`);
    return;
  }

  let recordHash = null;
  if (
    body &&
    body.record &&
    body.record.payload &&
    typeof body.record.signature === "string"
  ) {
    recordHash = await sha256Hex(
      encoder.encode(canon({ payload: body.record.payload, signature: body.record.signature }))
    );
  }

  let chainRow;
  if (window.SentinelChain && typeof window.SentinelChain.readAnchor === "function") {
    const anchorRead = await window.SentinelChain.readAnchor({
      config: config || {},
      recordHashHex: recordHash,
      ethersLib: window.ethers,
    });
    chainRow = window.SentinelChain.buildChainRow(anchorRead, {
      config: config || {},
      recordHashHex: recordHash,
      metadata,
      signaturesValid: result.valid,
    });
  } else {
    chainRow = {
      state: "unavailable",
      tone: "amber",
      title: "Anchor check unavailable",
      detail:
        "The chain helper did not load, so this page makes no claim about an on-chain anchor. Signature checks above still stand.",
      testnetNote: "Sepolia is a testnet demo of the mechanism, not production-grade trust.",
    };
  }

  $("verify-loading").hidden = true;
  $("verify-app").hidden = false;
  await render(body, result, chainRow);
}

document.addEventListener("DOMContentLoaded", boot);
