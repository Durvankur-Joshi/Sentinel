/* Sentinel operator page (/issue) — MetaMask anchor/revoke on Sepolia.
 *
 * Flow (spec 9.4): connect MetaMask -> check network -> anchor(recordHash)
 * through the registry contract -> wait for the receipt -> POST the tx hash
 * and block to the backend, which re-checks the receipt independently.
 * All server and chain data enters the page through textContent / DOM nodes.
 */

"use strict";

const state = {
  config: null,
  record: null,
  provider: null,
  signer: null,
  account: null,
  networkId: null,
  balance: null,
  busy: false,
};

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
    else if (key.startsWith("on") && typeof value === "function") {
      node.addEventListener(key.slice(2), value);
    } else if (value === true) node.setAttribute(key, "");
    else node.setAttribute(key, String(value));
  }
  appendChildren(node, children);
  return node;
}

const $ = (id) => document.getElementById(id);

function showError(message) {
  const box = $("issue-error");
  box.textContent = message;
  box.hidden = false;
}

function clearError() {
  $("issue-error").textContent = "";
  $("issue-error").hidden = true;
}

function setTone(node, tone) {
  node.className = `notice notice-${tone}`;
}

function shortError(error) {
  if (!error) return "unknown error";
  if (error.code === "ACTION_REJECTED") return "Transaction rejected in MetaMask.";
  if (error.shortMessage) return error.shortMessage;
  if (error.reason) return error.reason;
  return String(error.message || error);
}

async function api(path, options) {
  let response;
  try {
    response = await fetch(path, {
      headers: { "Content-Type": "application/json" },
      ...options,
    });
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
    const error = new Error(
      info.code ? `${info.code}: ${info.message || response.status}` : `HTTP ${response.status}`
    );
    error.code = info.code || null;
    error.status = response.status;
    throw error;
  }
  return body;
}

function chainName(chainId) {
  return Number(chainId) === 11155111 ? "Sepolia" : `Chain ${chainId}`;
}

function explorerUrl(kind, value) {
  const cfg = state.config;
  if (!cfg || !cfg.explorer || !value) return null;
  if (!window.SentinelChain) return null;
  return window.SentinelChain.explorerLink(cfg.explorer, kind, value);
}

function addExplorerLink(container, label, kind, value) {
  const url = explorerUrl(kind, value);
  if (url) {
    container.append(
      h("p", {},
        `${label}: `,
        h("a", { href: url, target: "_blank", rel: "noreferrer", class: "mono", text: value })
      )
    );
  } else {
    container.append(h("p", {}, `${label}: `, h("span", { class: "mono", text: String(value) })));
  }
}

function recordHashHex(record) {
  const raw = String(record.record_hash || "").trim().toLowerCase().replace(/^0x/, "");
  if (!/^[0-9a-f]{64}$/.test(raw)) return null;
  return "0x" + raw;
}

function resetTxStatus() {
  const box = $("tx-status");
  box.hidden = true;
  box.textContent = "";
  const links = $("tx-links");
  links.hidden = true;
  links.textContent = "";
}

function showTxStatus(tone, message) {
  const box = $("tx-status");
  setTone(box, tone);
  box.textContent = message;
  box.hidden = false;
}

/* ---------- step 1: config ---------- */

async function loadConfig() {
  const meta = $("config-meta");
  meta.textContent = "";
  try {
    state.config = await api("/api/config/chain");
  } catch (error) {
    showError(`Could not load chain configuration — ${error.message}`);
    return;
  }
  const cfg = state.config;
  const rows = [
    ["Network", `${chainName(cfg.chainId)} (chain id ${cfg.chainId})`],
    ["Registry contract", cfg.registry || "not configured"],
    ["Read-only RPC", cfg.rpcUrl || "not configured"],
    ["Explorer", cfg.explorer || "not configured"],
  ];
  for (const [label, value] of rows) {
    meta.append(
      h("dt", { text: label }),
      h("dd", { class: /Registry|RPC/.test(label) ? "mono" : "", text: String(value) })
    );
  }
  const warning = $("config-warning");
  if (!cfg.registry || !cfg.rpcUrl) {
    warning.textContent =
      "Chain configuration is incomplete. Deploy contracts/SentinelRegistry.sol to Sepolia, then set REGISTRY_ADDRESS and SEPOLIA_RPC_URL in .env (or sentinel/web/config.json). The verifier page needs the same values.";
    warning.hidden = false;
  } else {
    warning.hidden = true;
  }
  refreshButtons();
}

/* ---------- step 2: record ---------- */

function formatTime(iso) {
  const ms = Date.parse(iso);
  return Number.isFinite(ms) ? new Date(ms).toLocaleString() : String(iso);
}

function renderRecord() {
  const record = state.record;
  const detail = $("record-detail");
  const meta = $("record-meta");
  const stateBox = $("record-state");
  if (!record) {
    detail.hidden = true;
    refreshButtons();
    return;
  }
  detail.hidden = false;
  meta.textContent = "";
  const anchor = record.anchor || {};
  const rows = [
    ["Record id", record.record_id],
    ["Status", record.status],
    ["Issued", formatTime(record.issued_at)],
    ["Expires", formatTime(record.expires_at)],
    ["Record hash", record.record_hash],
    ["Anchor tx", anchor.tx || "not anchored yet"],
    ["Anchor block", anchor.block === null || anchor.block === undefined ? "—" : String(anchor.block)],
    ["Anchored at", anchor.anchored_at ? formatTime(anchor.anchored_at) : "not anchored yet"],
  ];
  for (const [label, value] of rows) {
    const isMono = ["Record id", "Record hash", "Anchor tx"].includes(label);
    meta.append(
      h("dt", { text: label }),
      h("dd", { class: isMono ? "mono" : "", text: String(value) })
    );
  }
  if (record.status === "revoked") {
    setTone(stateBox, "error");
    stateBox.textContent =
      "This record is revoked. Existing presentations fail verification, and it cannot be anchored or revoked again.";
  } else if (anchor.tx) {
    setTone(stateBox, "ok");
    stateBox.textContent =
      `Anchored on ${chainName(anchor.chain_id)} in block ${anchor.block}. Only the 32-byte record hash is on-chain.`;
  } else {
    setTone(stateBox, "warn");
    stateBox.textContent =
      "Signed, not anchored yet. Anyone can verify its signature, but there is no public timestamp or on-chain revocation status until it is anchored.";
  }
  stateBox.hidden = false;
  refreshButtons();
}

async function loadRecord() {
  clearError();
  resetTxStatus();
  const recordId = $("record-id").value.trim();
  if (!recordId) {
    showError("Enter a record id first (for example r_… from the worker wallet).");
    return;
  }
  try {
    state.record = await api(`/api/records/${encodeURIComponent(recordId)}`);
    try {
      window.localStorage.setItem("sentinel:lastRecord", state.record.record_id);
    } catch {
      /* storage is optional */
    }
    renderRecord();
  } catch (error) {
    state.record = null;
    renderRecord();
    showError(`Could not load record — ${error.message}`);
  }
}

/* ---------- step 3: wallet ---------- */

function renderWallet() {
  const meta = $("wallet-meta");
  if (!state.account) {
    meta.hidden = true;
    return;
  }
  meta.hidden = false;
  meta.textContent = "";
  const cfg = state.config || {};
  const rows = [
    ["Account", state.account],
    ["Network", `${chainName(state.networkId)} (chain id ${state.networkId})`],
    ["Balance", `${state.balance} ETH`],
    ["Registry contract", cfg.registry || "not configured"],
  ];
  for (const [label, value] of rows) {
    meta.append(
      h("dt", { text: label }),
      h("dd", { class: /Account|Registry/.test(label) ? "mono" : "", text: String(value) })
    );
  }
}

async function connectWallet() {
  clearError();
  const missing = $("wallet-missing");
  missing.hidden = true;
  if (!window.ethereum) {
    missing.textContent =
      "MetaMask was not found in this browser. Install MetaMask to anchor or revoke from this page. Already-anchored records still verify in /v/{id} with no wallet, and pre-anchored demo records keep the demo moving if MetaMask or gas is unavailable.";
    missing.hidden = false;
    return;
  }
  if (!window.ethers) {
    showError(
      "ethers.js did not load from the pinned CDN, so MetaMask transactions cannot be built. Check your network or content blocker and reload."
    );
    return;
  }
  if (!window.SentinelChain) {
    showError("chain.js did not load; reload the page.");
    return;
  }
  const cfg = state.config;
  if (!cfg) {
    showError("Chain configuration is not loaded yet.");
    return;
  }
  try {
    const provider = new window.ethers.BrowserProvider(window.ethereum);
    await provider.send("eth_requestAccounts", []);
    let network = await provider.getNetwork();
    if (Number(network.chainId) !== Number(cfg.chainId)) {
      try {
        await provider.send("wallet_switchEthereumChain", [
          { chainId: "0x" + Number(cfg.chainId).toString(16) },
        ]);
      } catch (switchError) {
        showError(
          `MetaMask is on chain ${network.chainId}, but Sentinel is configured for ${chainName(cfg.chainId)} (chain id ${cfg.chainId}). Switch the network in MetaMask and connect again. (${shortError(switchError)})`
        );
        return;
      }
      network = await provider.getNetwork();
      if (Number(network.chainId) !== Number(cfg.chainId)) {
        showError(
          `MetaMask is still on chain ${network.chainId}; expected ${chainName(cfg.chainId)} (chain id ${cfg.chainId}).`
        );
        return;
      }
    }
    const signer = await provider.getSigner();
    const account = await signer.getAddress();
    const balance = await provider.getBalance(account);
    state.provider = provider;
    state.signer = signer;
    state.account = account;
    state.networkId = Number(network.chainId);
    state.balance = window.ethers.formatEther(balance);
    renderWallet();
    refreshButtons();
  } catch (error) {
    showError(`Could not connect MetaMask — ${shortError(error)}`);
  }
}

/* ---------- step 4: anchor + revoke ---------- */

function refreshButtons() {
  const record = state.record;
  const cfg = state.config;
  const connected = Boolean(state.signer && state.account);
  const configReady = Boolean(cfg && cfg.registry && cfg.rpcUrl);
  const recordId = $("record-id");
  const loadBtn = $("load-record");
  const anchorBtn = $("anchor-btn");
  const revokeBtn = $("revoke-btn");
  const hint = $("anchor-hint");
  const actions = $("actions-card");

  loadBtn.disabled = state.busy;
  actions.hidden = !connected;

  if (!record) {
    anchorBtn.disabled = true;
    revokeBtn.disabled = true;
    hint.textContent = "Load a record first.";
  } else if (record.status === "revoked") {
    anchorBtn.disabled = true;
    revokeBtn.disabled = true;
    hint.textContent = "Record is revoked.";
  } else if (!configReady) {
    anchorBtn.disabled = true;
    revokeBtn.disabled = true;
    hint.textContent = "Registry/RPC are not configured.";
  } else {
    const anchored = Boolean(record.anchor && record.anchor.tx);
    anchorBtn.disabled = state.busy || anchored || !recordHashHex(record);
    revokeBtn.disabled = state.busy;
    if (anchored) hint.textContent = "Already anchored — one hash per record.";
    else hint.textContent = `Will anchor 0x${String(record.record_hash).slice(0, 12)}… on ${chainName(cfg.chainId)}.`;
  }
  if (state.busy) {
    loadBtn.disabled = true;
    anchorBtn.disabled = true;
    revokeBtn.disabled = true;
  }
  $("connect-wallet").disabled = state.busy;
  recordId.disabled = state.busy;
}

function contractFor(signer) {
  return new window.ethers.Contract(
    state.config.registry,
    window.SentinelChain.REGISTRY_ABI,
    signer
  );
}

async function anchorOnChain() {
  clearError();
  resetTxStatus();
  const record = state.record;
  const cfg = state.config;
  if (!record || !cfg || !state.signer) return;
  if (record.status === "revoked") {
    showError("A revoked record cannot be anchored.");
    return;
  }
  const hashHex = recordHashHex(record);
  if (!hashHex) {
    showError("This record has no valid 32-byte record_hash to anchor.");
    return;
  }
  if (!window.ethers) {
    showError("ethers.js did not load from the pinned CDN.");
    return;
  }
  state.busy = true;
  refreshButtons();
  const links = $("tx-links");
  try {
    const registry = contractFor(state.signer);
    const tx = await registry.anchor(hashHex);
    showTxStatus("warn", `Anchor transaction sent: ${tx.hash}. Waiting for MetaMask / block confirmation…`);
    links.hidden = false;
    links.textContent = "";
    addExplorerLink(links, "Transaction", "tx", tx.hash);
    const receipt = await tx.wait();
    showTxStatus("warn", "Transaction mined. Asking the server to verify the receipt and Anchored event…");
    const updated = await api(`/api/records/${encodeURIComponent(record.record_id)}/anchor`, {
      method: "POST",
      body: JSON.stringify({
        tx_hash: tx.hash,
        block: receipt.blockNumber,
        chain_id: cfg.chainId,
      }),
    });
    state.record = updated;
    renderRecord();
    showTxStatus(
      "ok",
      `Anchored on ${chainName(cfg.chainId)} in block ${updated.anchor.block}. The server re-read the receipt and saw the Anchored event for this record hash.`
    );
    addExplorerLink(links, "Transaction", "tx", updated.anchor.tx);
  } catch (error) {
    const message = error && error.code && !String(error.code).startsWith("ACTION")
      ? `Server refused the anchor — ${error.message}`
      : `Anchor failed — ${shortError(error)}`;
    showTxStatus("error", message);
  } finally {
    state.busy = false;
    refreshButtons();
  }
}

async function revokeRecord() {
  clearError();
  resetTxStatus();
  const record = state.record;
  const cfg = state.config;
  if (!record || !cfg) return;
  const reason = $("revoke-reason").value.trim();
  if (!reason) {
    showError("A reason is required to revoke a record.");
    return;
  }
  if (record.status === "revoked") {
    showError("This record is already revoked.");
    return;
  }
  const anchored = Boolean(record.anchor && record.anchor.tx);
  if (anchored && !state.signer) {
    showError("Connect the operator wallet to revoke an anchored record on-chain.");
    return;
  }
  if (anchored && !window.ethers) {
    showError("ethers.js did not load from the pinned CDN.");
    return;
  }
  state.busy = true;
  refreshButtons();
  const links = $("tx-links");
  try {
    let revokeTx = null;
    if (anchored) {
      const hashHex = recordHashHex(record);
      if (!hashHex) {
        showError("This record has no valid 32-byte record_hash to revoke on-chain.");
        return;
      }
      const registry = contractFor(state.signer);
      const tx = await registry.revoke(hashHex);
      showTxStatus("warn", `Revoke transaction sent: ${tx.hash}. Waiting for confirmation…`);
      links.hidden = false;
      links.textContent = "";
      addExplorerLink(links, "Transaction", "tx", tx.hash);
      await tx.wait();
      revokeTx = tx.hash;
    }
    showTxStatus("warn", "Transaction mined (or not needed). Recording the off-chain revocation…");
    const done = await api(`/api/records/${encodeURIComponent(record.record_id)}/revoke`, {
      method: "POST",
      body: JSON.stringify(revokeTx ? { reason, revoke_tx: revokeTx } : { reason }),
    });
    state.record = await api(`/api/records/${encodeURIComponent(record.record_id)}`);
    renderRecord();
    const where = revokeTx
      ? `on-chain (tx ${revokeTx}) and off-chain`
      : "on the off-chain revocation list (the record was not anchored)";
    showTxStatus(
      "ok",
      `Revoked ${where} at ${done.revoked_at} (${done.reason}). Every existing presentation now fails verification.`
    );
    if (revokeTx) addExplorerLink(links, "Revoke transaction", "tx", revokeTx);
  } catch (error) {
    const message = error && error.code && !String(error.code).startsWith("ACTION")
      ? `Server refused the revocation — ${error.message}`
      : `Revoke failed — ${shortError(error)}`;
    showTxStatus("error", message);
  } finally {
    state.busy = false;
    refreshButtons();
  }
}

/* ---------- wire up ---------- */

async function boot() {
  $("load-record").addEventListener("click", loadRecord);
  $("connect-wallet").addEventListener("click", connectWallet);
  $("anchor-btn").addEventListener("click", anchorOnChain);
  $("revoke-btn").addEventListener("click", revokeRecord);
  $("record-id").addEventListener("keydown", (event) => {
    if (event.key === "Enter") loadRecord();
  });

  await loadConfig();

  const params = new URLSearchParams(window.location.search);
  let initial = params.get("record") || "";
  if (!initial) {
    try {
      initial = window.localStorage.getItem("sentinel:lastRecord") || "";
    } catch {
      initial = "";
    }
  }
  if (initial) {
    $("record-id").value = initial;
    await loadRecord();
  }
  if (!window.ethereum) {
    const missing = $("wallet-missing");
    missing.textContent =
      "MetaMask was not found in this browser. Install MetaMask to anchor or revoke from this page. Already-anchored records still verify in /v/{id} with no wallet, and pre-anchored demo records keep the demo moving if MetaMask or gas is unavailable.";
    missing.hidden = false;
  }
  refreshButtons();
}

document.addEventListener("DOMContentLoaded", boot);
