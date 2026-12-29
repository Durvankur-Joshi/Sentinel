# Sentinel

**Verified, privacy-first skill records built from real work.**

Sentinel (formerly ProofMark) is the prototype for Incursion 2027, Problem Statement 4, sponsored by Rings (The Painsparc Company). It turns a worker's consented, signed work-session logs into a signed, privacy-preserving skill record, anchored by hash on Ethereum Sepolia, which an employer can verify in the browser in under 60 seconds.

> **Status: D1 Foundations, D2 Validation, D3 Records, D4 Web3, D5 Agents + LLM and D6 Evaluation complete.** Packaging and submission are built in D7 (see [Build status](#build-status)). Live LLM calls need `GEMINI_API_KEY`; without it the Evidence Agent uses its deterministic fallback and summaries use fixed templates (all D5 tests use fake Gemini clients and never touch the network). D6's frozen test split ran the deterministic systems (B1/B2/A1) and the tamper test; the live LLM ablations (A2/Full) and the external timed verification trials were not run — see [What D6 delivers](#what-d6-delivers) for the honest reasons and how to run them. The Sepolia deployment step needs operator credentials (throwaway wallet + RPC URL) in `.env`; contract, flow and verifier are tested against mocked receipts/RPC.

## What the demo must make obvious

1. **Real work in, evidence out:** a record is built only from sessions the worker consented to.
2. **Gaming is caught:** scripted fakes and padded profiles are flagged; uncertain cases go to a human.
3. **Tamper-evident:** any edit fails verification (signature) and the on-chain hash no longer matches.
4. **User in control:** name and college are hidden by default and revealed per employer.
5. **Honest:** the verifier states what a signature and an anchor prove, and what they do not.

## Source of truth

- [`SENTINEL_PROTOTYPE_SPEC.md`](SENTINEL_PROTOTYPE_SPEC.md) — primary specification (wins on any conflict).
- `SENTINEL_BUILD_GUIDE.md` — secondary reference. **Not present in this workspace**; nothing in D1 depends on it. [ASSUMPTION] D1 was built from the prototype spec alone.

## Safety rules (non-negotiable)

- **Synthetic data only.** No real personal data, real logs, real keys or real money anywhere.
- **Testnet only (Sepolia), throwaway wallet only.**
- **Never commit `.env`, `keys/` or any key material.** Both are git-ignored; keys are written with mode 600.
- **Agents propose, code decides.** The Evidence Agent chooses read-only tools within a call and token budget, but its `finalize.status_hint` is stored as untrusted advice and score/status are recomputed by code from all findings. The LLM Reviewer has no tools, cannot approve/issue or output a score, and can only add findings or force human review. The mock signer signs log batches; validation signs records only for accepted results.
- **No floats** in anything hashed or signed. Canonical JSON rejects floats, Python and JS.
- **Only a 32-byte record hash goes on-chain** (Sepolia). Never names, colleges, disclosures, salts, logs or summaries. Sepolia is a testnet demo of the mechanism, not production-grade trust.

## Build status

| Phase | Scope | Status |
|---|---|---|
| D1 | Repo, CI, lint; canonical JSON + shared vectors (Python + Node); crypto; keys; DB; generator v1 + mock Rings signer; ingest + integrity checks | **Done** |
| D2 | Features; rules R1–R8; scoring + router; consent; validation pipeline; review queue + console v1; API (validation path) | **Done** |
| D3 | Record builder; selective disclosure; holder-bound presentations; verifier page; card + QR; expiry + revocation | **Done** |
| D4 | `SentinelRegistry.sol` + Hardhat tests; Sepolia deploy; `/issue` + MetaMask; anchor API with receipt check; verifier chain row | **Done** (deploy needs operator `.env`) |
| D5 | Evidence agent + deterministic fallback; LLM reviewer + injection fixture; Summary Agent (EN + HI/MR) | **Done** |
| D6 | Hard-case personas; tune on dev; one frozen run on test; baselines + ablations; timed verification trials | **Done** (A2/Full and timed human trials not run; reasons documented) |
| D7 | README, demo rehearsal, video, submission | Not started |

## Setup

```bash
python3.12 -m venv .venv && source .venv/bin/activate
pip install -e ".[dev]"
cp .env.example .env                      # fill values; never commit .env
python -m sentinel.keys init              # keys/issuer_p256.pem + keys/rings_sim_p256.pem + keys/holder_p256.pem, mode 600
(cd contracts && npm install && npx hardhat test)   # SentinelRegistry unit tests (offline Hardhat network)
```

D5 model configuration comes from `.env` / `Settings` (never hard-coded in call sites): `GEMINI_API_KEY` (blank = deterministic fallback and no network calls), `SENTINEL_MODEL` (default `gemini-3.7-flash`), `SENTINEL_MODEL_FALLBACK` (default `gemini-3.5-flash`), `AGENT_MAX_CALLS` (default 8 tool calls) and `AGENT_TOKEN_CEILING` (default 30000 estimated tokens). Model ids should be verified in your own account. `google-genai` is a normal Python dependency in `pyproject.toml` (`pip install -e ".[dev]"`, Apache-2.0; 3.12.0 in the dev venv), not a CDN script.

### Generate and ingest synthetic logs

```bash
python -m sentinel.generator --persona genuine --seed 7 --out data/batch.json
python -m sentinel.generator --all --seeds 0-99 --out data/dev/
```

The generator content is deterministic per `(persona, seed)`; only the ECDSA signature nonce differs between runs. Each batch is signed with the mock Rings signer (`keys/rings_sim_p256.pem`). Personas in v1:

| Persona | Shape |
|---|---|
| `genuine` | 8–12 sessions over 4 weeks, gap CV 0.5–1.2, lognormal durations by difficulty, 72–94% success, varied artifacts |
| `padded` | 10–14 sessions, 82–94% difficulty-1 tasks, idle share 65–85%, near-duplicate artifacts from three themes |
| `scripted_fake` | 4–6 sessions of 42–50 tasks each in about 20 minutes, gap CV 0.02–0.1, durations below the difficulty minimum, one template artifact |

### Run the review console, worker wallet and operator page (D2–D5)

```bash
python -m sentinel.keys init               # once; keys stay out of git
uvicorn sentinel.app:app --reload          # http://127.0.0.1:8000 -> /review
```

`POST /api/demo/ingest/{persona}` loads one synthetic batch per call; without a `seed` it picks the lowest seed not yet stored, so repeated calls keep adding data. Then: `POST /api/consents` -> `POST /api/evidence/run` -> watch the queue at `/review`, approve or reject with a note.

D3–D4 add worker, operator and employer pages:

- **`/app` (worker wallet):** load a persona's logs, tick the sessions to consent to, run the validation, read **What the agent did** (every tool call with arguments, result size, phase and error; Evidence Agent or deterministic fallback mode; LLM Reviewer advice or why it was skipped), issue the signed record (only when `verified`), read the summary in English / Hindi / Marathi with fixed localized limitations, revoke it, pick fields to reveal (including `summary_en` and `summary_hi|mr`), set audience + link lifetime, and get a share card with a server-side QR SVG. After issuing, a link opens `/issue?record=r_…` for anchoring. The optional **Download PNG** uses `html-to-image@1.11.11` from jsDelivr; everything else works without it.
- **`/issue` (operator, MetaMask):** shows the chain config, lets the operator load a record, connects MetaMask, checks the network, shows account + balance, then calls `SentinelRegistry.anchor(recordHash)` or `revoke(recordHash)` and posts the tx hash to the backend for receipt verification. Without MetaMask it shows a clear message; pre-anchored records keep working without a wallet.
- **`/v/{presentation_id}` (employer verifier):** fetches the presentation, `/.well-known/issuer.json`, `/api/revocations`, `/api/config/chain` and the public record metadata, then re-runs signature, disclosure, binding and Sepolia registry checks in the browser (WebCrypto + read-only ethers). It shows three blocks: verdict banner, what was shared (revealed fields, audience, expiry, hidden-field count, check list), and what this proves / does not prove, plus the on-chain row with contract address, issuer address, block time and explorer tx link when anchored. RPC failure shows amber "Anchor check unavailable", never green. WebCrypto requires `http://localhost` or HTTPS.
- A stranger can verify with no wallet and no account. For a quick run: open `/app`, pick `genuine`, go through steps 1–5, then open the presentation link in a private window. Edit a copy of the presentation JSON (or revoke the record from `/app`) to see verification fail.

### Deploy the registry to Sepolia (D4)

```bash
cp .env.example .env                          # never commit .env
# Fill SEPOLIA_RPC_URL and DEPLOYER_PRIVATE_KEY with a THROWAWAY testnet wallet
# (never a wallet holding real funds). Get test ETH from a Sepolia faucet.
(cd contracts && npm install && npx hardhat test)
(cd contracts && npx hardhat run scripts/deploy.ts --network sepolia)
# Put the printed address in .env as REGISTRY_ADDRESS and/or in
# sentinel/web/config.json as "registry" (set "rpcUrl" there or via SEPOLIA_RPC_URL).
```

For the demo, the deployer wallet is owner and an allowed issuer. Use MetaMask with that throwaway account on Sepolia. The deploy script refuses any chain other than Sepolia (`11155111`). Verification on Sepolia Etherscan is optional. The operator page needs the `ethers@6.15.0` CDN script and MetaMask; the verifier only needs the read-only RPC.

### Tests and checks

```bash
ruff check .
pytest -q
PYTHON=.venv/bin/python node tests/js/verify_crosscheck.mjs   # canon.js vectors + Python<->Node ES256 + presentation vector
node tests/js/chain_crosscheck.mjs        # verifier chain row states (mocked RPC: anchored/not anchored/revoked/down)
(cd contracts && npx hardhat test)        # SentinelRegistry contract tests
```

CI (`.github/workflows/ci.yml`) runs ruff, pytest on Python 3.11/3.12/3.13, the Node cross-checks and Hardhat tests.

## What D1 delivers

- **`sentinel/canon.py`** — canonical JSON: UTF-8, sorted keys, no whitespace, no floats, ASCII-only keys. `tests/vectors/canon_vectors.json` holds shared vectors (including Hindi and nested objects) checked in Python and in Node.
- **`sentinel/crypto.py`** — base64url, SHA-256, ES256 sign/verify with DER↔raw `r||s` conversion, JWK export/import, kid derivation, disclosure helpers (`make_disclosure`, `digest_of`).
- **`sentinel/keys.py`** — `python -m sentinel.keys init` creates `keys/issuer_p256.pem` and `keys/rings_sim_p256.pem` (mode 600, directory 700); existing keys are kept unless `--force`.
- **`sentinel/models.py`, `sentinel/db.py`** — SQLAlchemy 2.x models for all 11 tables of spec section 7.3, SQLite engine with foreign keys on, audit-log helper.
- **`sentinel/generator/`** — deterministic synthetic batch generator (three personas), artifact pools/templates, mock Rings signer.
- **`sentinel/sources/`** — `LogSource` protocol, `SyntheticSource`, `RingsSource` stub (raises `NotImplementedError` until Rings docs arrive).
- **`sentinel/ingest.py`** — four integrity checks: batch signature, hash chain (genesis link, `prev_hash`, strict `seq`, `chain_tip`), timestamps, artifact hash/size. A batch passes only if all four pass; otherwise it is `unverifiable`, stored with `verified=False`, and no events are stored.

## What D2 delivers

- **`sentinel/features.py`** — features computed once per session and stored in `events.features` (durations, idle seconds/share, overlap seconds/share via a sweep line, difficulty-1 share and success rate over completed work events, skills, artifact counts). All integers: seconds and basis points. `ensure_event_features` repairs rows written before features existed; `session_summaries_for_user` lists a worker's sessions.
- **`sentinel/rules/`** — rules R1–R8, one file per rule, registered in order. Every rule returns findings (weight in bp, severity, explanation, evidence refs) plus the integer metrics behind its decision, so the console can show the numbers. R6 compares word-5-gram shingles (Jaccard, integer bp) against the other consented artifacts and a fixed 50-item invented reference corpus.
- **`sentinel/scoring.py`** — score = 10000 − capped deduction. Rule weights sum directly; the LLM reviewer contributes high 1500 / medium 700 / low 0 bp, capped at 3000 bp total; the total deduction is capped at 10000 bp.
- **`sentinel/router.py`** — maps integrity + score + findings to `verified`, `needs_review`, `flagged` or `unverifiable`, with plain-word reasons (spec 6.6, plus the documented padded-profile resolution below).
- **`sentinel/consent.py`** — the worker records which of their verified sessions may be validated, for what purpose, for how long (1–365 days). The validation pipeline reads nothing outside `consent.session_ids`.
- **`sentinel/validation.py`** — the deterministic pipeline: consent active -> events of consented sessions -> rules -> score -> route -> stored Validation + Findings, and a ReviewItem when a human must look. The stored result carries score breakdown, per-rule numbers, per-session timelines, cited artifact excerpts (≤500 chars) and route reasons.
- **`sentinel/review.py`** — the queue (pending/approved/rejected, oldest first, with age, score and findings) and decisions: **Approve** makes the validation `verified`, **Reject** makes it `flagged`; both require a note and are audited.
- **`sentinel/app.py` + `sentinel/web/`** — the D2 API surface (below) and the review console v1 at `/review` (queue tabs, case view with findings and evidence chips, per-session timeline lanes, artifact excerpts, numbers behind each rule, decision form). Vanilla JS, no build step; untrusted text is rendered with `textContent` only.
- **API (D2 scope):** `POST /api/demo/ingest/{persona}` (201, optional `{seed}`), `GET /api/users/{id}/sessions`, `POST /api/consents`, `POST /api/evidence/run`, `GET /api/validations/{id}`, `GET /api/review/queue?state=`, `POST /api/review/{item_id}/decision`, plus `/review` and `/static`. Errors are always `{"error": {"code", "message"}}`. Record, presentation and revoke endpoints arrived in D3; chain/anchor endpoints arrived in D4; the summary endpoint and agent/LLM fields in validation payloads arrived in D5.

## What D3 delivers

- **`sentinel/issuer.py`** — issues a signed record only from a validation whose effective status is `verified` (unverified cases return `not_verified`; a human approval in `/review` makes a case issuable). The payload carries `record_id`, `schema=sentinel/1`, `issuer`, issuer `kid`, `issued_at`, `expires_at` (90 days), validation summary, `evidence_commitment` (sorted chain tips of the consented batches), `cnf` (holder public JWK) and `_sd` (digests of the hideable fields plus 4 decoys, sorted and unique; the field list grew from five to seven in D5 when the summary fields were added). Name, college, skills, stats, summaries and limitations never appear in the payload — only in salted disclosure triples stored server-side (`salts_json`, never returned by the API). `record_hash = sha256(canon({payload, signature}))` is the only value D4 will anchor. Also: off-chain revocation (`POST /api/records/{id}/revoke`, public list), `issuer_document()` for `/.well-known/issuer.json`, and `record_metadata()` (no salts).
- **`sentinel/presenter.py`** — builds a holder-bound presentation (spec 8.3): the chosen disclosures sorted by field name, `binding = {aud, nonce, iat, exp, record_id, sdh, sig}` where `sdh = b64u(sha256(canon(disclosures)))` and `sig` is the holder's ES256 signature over `canon({aud, nonce, iat, exp, record_id, sdh})`. Hidden fields never leave the wallet. Revoked or expired records cannot be presented; `fields` must be known hideable fields; `audience` 1–200 chars; `ttl_minutes` 1–10080.
- **`sentinel/verifier.py`** — Python mirror of the browser verifier for tests: shape, issuer key by `kid`, issuer signature, record expiry, revocation list, each disclosure digest in `_sd`, holder binding (record id, time window, `sdh`, holder signature against `cnf`). Returns named steps with pass/fail details and an honest "does not prove skill or authorship" note.
- **`sentinel/keys.py`** — `keys init` now also creates `keys/holder_p256.pem` (mode 600); existing keys are still kept, so running it on an old key directory adds only the missing holder key.
- **`sentinel/web/`** — `canon.js` (browser canonical-JSON twin), `app.html` + `app.js` + `card.js` (worker wallet and share card), `verify.html` + `verify.js` (browser verifier using WebCrypto; DOM-safe textContent rendering), plus D3 styles in `style.css`.
- **API (D3 scope):** `POST /api/records` (201; 409 `not_verified`, 404 `validation_not_found`), `GET /api/records/{id}` (no salts), `POST /api/records/{id}/revoke`, `GET /api/revocations`, `POST /api/presentations` (201), `GET /api/presentations/{id}` (spec 8.3 body), `GET /api/presentations/{id}/qr` (SVG, `image/svg+xml`), `GET /.well-known/issuer.json`, `/app`, `/v/{presentation_id}`. Missing issuer or holder key returns 503 `keys_unavailable` with the `keys init` hint.
- **Tests and vectors:** `tests/test_issuer.py`, `tests/test_presenter.py`, `tests/test_verifier.py`, `tests/test_api_d3.py`, and `tests/vectors/presentation_vector.json` (fixed test-only P-256 keys) verified end-to-end by `tests/js/verify_crosscheck.mjs` using the real browser `canon.js`, including tampered payload/signature/disclosure/audience/window cases.

## What D4 delivers

- **`contracts/SentinelRegistry.sol`** — the spec 9.2 contract (`pragma ^0.8.24`): `owner`, `isIssuer` allowlist, `anchors[bytes32] = {issuer, timestamp, revoked}`, `setIssuer`, `anchor`, `revoke`, `status`, and the `Anchored` / `Revoked` / `IssuerSet` events. Only the 32-byte record hash is stored. The deployer is owner and an allowed issuer; only the owner manages issuers and only the original issuer can revoke.
- **Hardhat project (`contracts/`)** — `hardhat.config.ts` (Solidity 0.8.24, source `SentinelRegistry.sol` directly in `contracts/` per spec layout, Sepolia network from `../.env`), `scripts/deploy.ts` (refuses non-Sepolia chains), and `test/SentinelRegistry.test.ts` (9 tests: owner adds/removes issuers, non-issuer cannot anchor, double-anchor reverts, only original issuer can revoke, unknown record reverts, status tuple, per-issuer separation, `IssuerSet` and `Anchored` events).
- **`sentinel/anchor.py`** — chain config loader (`sentinel/web/config.json`, overridden by non-empty env values), a minimal injectable JSON-RPC client (`eth_chainId`, `eth_getTransactionReceipt`), and `anchor_record()`. The backend never trusts the client's anchor claim: it checks the RPC chain id, transaction status, block number, `to` == configured registry, the `Anchored` event topic0, the exact 32-byte record hash topic, and parses the issuer address and timestamp from the event before storing `anchor_tx`, `anchor_chain_id`, `anchor_block`, `anchored_at` and an audit row `record.anchored`.
- **API (D4 scope):** `POST /api/records/{id}/anchor` (`{tx_hash, block, chain_id}`, returns record metadata) and `GET /api/config/chain` (`{chainId, rpcUrl, registry, explorer}`). A malformed/random tx hash or mismatched event is 400; missing receipt/duplicate anchor/revoked record is 409; missing registry/RPC config or unreachable RPC is 503; RPC chain mismatch/error is 502.
- **`sentinel/web/chain.js`** — shared browser chain helper: `readAnchor` (read-only `status(bytes32)` through ethers v6), `buildChainRow` (anchored green / not anchored amber / revoked red / unavailable amber) and `combineVerdict` (revoked on-chain overrides everything; failed signatures stay red; valid signatures with missing anchor state stay amber). No anchor claim is ever made when RPC, config or ethers is missing.
- **`/issue` (`issue.html`, `issue.js`)** — operator page using MetaMask + pinned `ethers@6.15.0`: load a record, connect wallet, switch to the configured chain, show network/account/balance, anchor on Sepolia, revoke on-chain then record the off-chain revocation with `revoke_tx`, and show tx status + Sepolia explorer links. No MetaMask shows a clear message.
- **Verifier chain row** — `/v/{id}` loads ethers v6 (pinned) + `chain.js`, recomputes `record_hash` from the presentation, reads the registry with no wallet, and shows the on-chain row with contract address, issuer address, block time, explorer tx link, testnet disclaimer, and honest failure states (RPC down / ethers missing / not anchored = amber, revoked on-chain = red). An edited copy fails signatures and its recomputed hash is not anchored.
- **Tests:** `tests/test_anchor.py` (valid receipt, event parsing, every mismatch, RPC error mapping, config precedence), `tests/test_api_d4.py` (chain config, full anchor flow with mocked RPC, random/malformed hash 400, wrong event rejected, missing config 503, revoke with tx, `/issue` assets), `tests/js/chain_crosscheck.mjs` (anchored / not anchored / revoked / RPC down + verdict combination).

## What D5 delivers

- **`sentinel/orchestrator.py`** — deterministic state machine for spec 6.1: `INGESTED -> CONSENTED -> CHECKING -> {VERIFIED | NEEDS_REVIEW | FLAGGED | UNVERIFIABLE}` and `VERIFIED / REVIEW_APPROVED -> ISSUED -> ANCHORED -> SHARED`. Illegal transitions raise `OrchestratorError`; every transition records an `audit_log` row (`actor`, `action`, `ref`, `detail`). Existing audit action names are mapped (`ingest.verified`, `consent.created`, `validation.checking`, `validation.completed`, `review.approved`, `record.issued`, `record.anchored`, `presentation.created`). `run_validation` now records `validation.checking` before `validation.completed` (existing exact-audit tests were deliberately updated).
- **`sentinel/tools.py`** — the six Consent-scoped read-only tools from spec 6.2: `list_consented_sessions`, `get_session_features`, `run_rule`, `compare_artifacts`, `request_llm_review`, `finalize`. The consent check lives in the `ToolBox` wrapper: any session/event outside the consent returns `session_not_consented` / `event_not_consented` and is logged. The wrapper enforces `AGENT_MAX_CALLS` (`budget_exceeded`) and persists one compact `AgentLogEntry` per call (`name`, `args`, `result_size`, `phase`, `error`). `request_llm_review` is cached per validation run. `finalize` only stores untrusted `status_hint` and `notes`; it never changes score or status.
- **`sentinel/agent.py`** — Evidence Agent manual Gemini function-calling loop with `AutomaticFunctionCallingConfig(disable=True)`, temperature 0, primary `SENTINEL_MODEL` with `SENTINEL_MODEL_FALLBACK` on error, at most `AGENT_MAX_CALLS` tool calls and `AGENT_TOKEN_CEILING` estimated tokens. The agent chooses which sessions to inspect and in what order. If the model is missing, errors, returns no tool call, returns an invalid call, or hits the call/token budget, `fallback_all_rules` runs every rule on every consented session and returns the same `AgentRun` shape with fallback log entries. Tests use fake clients/fallback only; no network.
- **`sentinel/llm_review.py`** — LLM Reviewer (Gemini structured output, no tools) with Pydantic `LLMFinding` / `ReviewOut` (`extra="forbid"`), `response_mime_type="application/json"` and `response_schema=ReviewOut`. Prompt is compact JSON: session stats, skill tags, rule findings, and up to 5 artifact excerpts of at most 500 characters wrapped in `<artifact id="...">...</artifact>`, with closing tags escaped and a system prompt treating artifact text as untrusted data. Malformed/malformed-schema replies are rejected and retried once, then skipped. Severity weights are appended as `rule_id="LLM"` findings (high 1500 / medium 700 / low 0 bp, total cap 3000 bp); `inconsistent` or `uncertain` below 6000 confidence forces `needs_review`; `consistent` changes nothing. Every model call writes `llm.reviewed` audit with prompt SHA-256, model, attempts, response and error (including retry failures); no audit row is written for a no-key skip. Triggers on score 5000–8999 or any R5/R6 finding, except already-`flagged` cases (see assumptions).
- **`sentinel/summary.py`** — Summary Agent: code computes the fact sheet per skill (completed event count, success basis points and integer percent, max difficulty, active hours, tuned level) before generation. Levels: Advanced ≥12 events, success ≥8000 bp and max difficulty ≥4; Intermediate ≥6 events and max difficulty ≥3; else Beginner. Gemini only paraphrases the fact sheet into 2–3 English sentences and translates them to Hindi and Marathi; every number in output (including Devanagari digits after normalization) must exist in the fact sheet, otherwise that language falls back to a deterministic two-sentence template. The limitations paragraph is fixed text in English, Hindi and Marathi and is never generated. The signed fields follow spec 7.2: `summary_en`, `summary_hi|mr` = `{"hi": ..., "mr": ...}`, and scalar English `limitations`; the summary endpoint serves the localized fixed limitations text.
- **Validation result shape (D5):** existing keys plus `llm` (used reviewer payload: `verdict`, `confidence_bp`, `findings` with `weight_bp`, `forced_review`, `model`, `prompt_sha256`, `attempts`; `None` when unused), `llm_skipped` (`not_triggered`, `no_api_key`, `invalid_response`, `model_error`), `agent` (mode/fallback/model/calls/`status_hint`/notes) and `agent_log` (structured tool-call entries). Deterministic fallback/no-key output keeps reruns byte-identical (`rerun.result == validation.result`).
- **API (D5 scope):** `GET /api/validations/{id}` now exposes `agent_log`, `agent`, `llm` and `llm_skipped`; `GET /api/summary/{record_id}?lang=en|hi|mr` returns `{record_id, lang, summary, limitations, available}`. Invalid `lang` is 422 `invalid_request`; missing record is 404 `record_not_found`; missing language on a record is 404 `summary_not_found`.
- **UI (D5):** `/app` shows "What the agent did" with structured tool calls (arguments, result size, phase, error), agent mode/fallback, untrusted notes, LLM advice or skip reason; a summary panel with EN/HI/MR language selector and localized fixed limitations; field toggles for `summary_en` and `summary_hi|mr`. `/review` shows LLM findings as advice and explains skipped reviews. `/v/{id}` and the share card render the summary fields (including the `summary_hi|mr` object) and localized/scalar limitations safely as text.
- **Tests:** `tests/test_orchestrator.py` (states/transitions/audit), `tests/test_agent.py` (consent refusal, read-only tools, budget, token ceiling, manual loop, model fallback, deterministic fallback, `finalize` hint ignored), `tests/test_llm_review.py` (trigger/skip, wrapped prompt, retry-then-skip, weights/cap, forced review, audit, injection fixture `tests/fixtures/injection_artifact.txt`), `tests/test_summary.py` (fact sheet/levels, number regex + Devanagari, templates, fixed limitations, mocked paraphrase/translation, model fallback), and `tests/test_api_d5.py` (summary endpoint, validation payload, UI hooks). All fake Gemini clients live in `tests/fakes.py`; no test touches the network.

### Development-set status (seeds 0–99, 100 batches per persona)

| Persona | Ground truth | Router status | Score | Rules triggered |
|---|---|---|---|---|
| `genuine` | genuine | 100/100 `verified` | 8500 | R8 only (1500) |
| `padded` | gaming | 100/100 `needs_review` | 4000 | R4 (2000) + R6 (4000) |
| `scripted_fake` | gaming | 100/100 `flagged` | 0 | R1, R2, R4, R6, R7 |
| `genuine_fast_expert` | genuine | 100/100 `verified` | 9970 avg | R8 on 2/100 |
| `genuine_night_owl` | genuine | 87 `verified` / 13 `needs_review` | 8175 avg | R8 on all 100; R7 on 13/100 |
| `careful_faker` | gaming | 100/100 `verified` | 9940 avg | R6 weak on 4/100 (still `verified`) |

Dev seeds 0–99 exist for tuning only; test seeds 1000–1299 are frozen for D6 and were run once after the code was committed. This table is the deterministic rules + router result with no API key configured: the Evidence Agent takes its deterministic fallback (all rules on all consented sessions, same output shape), and the LLM Reviewer is skipped (`no_api_key`) because the genuine score 8500 is in the review band and padded has R6, while scripted fake is already `flagged`. Tests mock the LLM Reviewer with fake clients.

## What D6 delivers

- **Hard-case personas** (`sentinel/generator/personas.py`, fictional profiles in `sentinel/sources/synthetic.py`):
  - `genuine_fast_expert` — 6–9 sessions, durations 115–180% of R2 minimums, natural gap CVs 400–900, 25–90 actions, difficulty 2–4, focused skills; tests false positives.
  - `genuine_night_owl` — 5–8 evening/night sessions starting 20:00–23:59; about 10% of seeds contain one 19–21 h continuous cram session so R7's stretch rule is exercised honestly (those seeds go to review, which is reported as a genuine false-positive cost, not hidden).
  - `careful_faker` — 10–14 sessions with legal durations, jittered timing (gap CV 500–1100), varied genuine-style artifacts, one idle event per session and difficulty-1 share kept under 70%; rules alone are expected to miss it.
- **Evaluation package** (`sentinel/eval/`): `metrics.py` (basis-point rates, Wilson 95% CIs, per-persona breakdown, trial summary), `run_eval.py` (B1 count-only, B2 signature-only, A1 rules-only, optional `--llm` A2 rules + LLM and Full rules + LLM + human oracle, frozen test split, committed JSON), `tamper.py` (200-record tamper harness), `results/test.json`.
- **Command:** `python -m sentinel.eval.run_eval --split dev` (or `--split test --out sentinel/eval/results/test.json`). `--llm` adds A2/Full using `GEMINI_API_KEY`; `--trials times.json` attaches recorded verification timings.
- **Frozen test run:** seeds 1000–1299 per persona, 1800 cases total, `rules_version` `2026.12-a`, evaluated commit `92cfc50ae3ac7f2aaee030a254d1314d5d2b8481`, committed in `sentinel/eval/results/test.json`. Parameters were tuned on dev only; the test split was run once after the harness was committed and not rerun after seeing results.

### Frozen test results (seeds 1000–1299, 300 per persona; rates in %, CIs in bp)

| System | Validation accuracy | False-positive rate | Review rate | Gaming miss rate | Gaming detection precision (95% CI) | Gaming detection recall (95% CI) |
|---|---|---|---|---|---|---|
| B1 count-only (≥8 completed tasks) | 50.00% | 0.00% | 0.00% | 100.00% | 0.00% (0.00–0.00) | 0.00% (0.00–0.43) |
| B2 signature-only | 50.00% | 0.00% | 0.00% | 100.00% | 0.00% (0.00–0.00) | 0.00% (0.00–0.43) |
| A1 rules only | 81.22% | 0.00% | 18.89% | 33.22% | 93.91% (91.78–95.51) | 66.78% (63.63–69.78) |
| A2 rules + LLM, no humans | **not run** | — | — | — | — | — |
| Full rules + LLM + human | **not run** | — | — | — | — | — |

Per-persona A1 results on test:

| Persona | Label | `verified` | `needs_review` | `flagged` | Validation accuracy | Review rate | Gaming miss rate |
|---|---|---|---|---|---|---|---|
| `genuine` | genuine | 299 | 1 | 0 | 99.67% | 0.33% | — |
| `padded` | gaming | 0 | 300 | 0 | 100.00% | 100.00% | 0.00% |
| `scripted_fake` | gaming | 0 | 0 | 300 | 100.00% | 0.00% | 0.00% |
| `genuine_fast_expert` | genuine | 300 | 0 | 0 | 100.00% | 0.00% | — |
| `genuine_night_owl` | genuine | 262 | 38 | 0 | 87.33% | 12.67% | — |
| `careful_faker` | gaming | 299 | 1 | 0 | 0.33% | 0.33% | 99.67% |

Honest reading of the numbers:

- **Careful faker is not caught by rules alone:** 299 of 300 careful-faker batches verified (gaming miss rate 99.67%). That is the intended hard case: the rules reduce gaming to timing/volume/text regularities and do not reliably detect a patient faker. Its only test catch was one `needs_review` route.
- **Night owl false positives are review traffic, not flags:** 13.00% of night-owl batches (38/300) were routed to human review by R7, and one plain `genuine` batch also reached review; none were `flagged` or `unverifiable`, so the strict false-positive rate (genuine ending flagged/unverifiable) is 0.00%. Those review cases still cost reviewer time (18.89% overall review rate).
- **Rules catch padded and scripted fake reliably:** 300/300 padded go to review and 300/300 scripted fakes are flagged; the pooled recall is 66.78% because the careful faker is mostly missed.
- **Baselines confirm the problem is not just signature validity:** every generated batch is validly signed and has ≥8 completed tasks, so B1 and B2 verify every gaming case (100% gaming miss rate, 50% accuracy).
- **A2 (rules + live LLM, no humans) and Full (A2 + human oracle) were not run on the frozen split.** The configured primary model (`gemini-3.7-flash`) returned `503 UNAVAILABLE` in an earlier smoke test and the `gemini-3.5-flash` fallback took 13–41 s per simple call; ~900–1000 LLM calls at that latency is impractical for this environment. The harness supports `--llm` and is tested with a fake LLM client that exercises A2's forced-review path and the Full human-oracle resolution; the frozen JSON records both as `not_run` with the reason. No numbers were invented for them. Re-run `python -m sentinel.eval.run_eval --split test --llm` when a responsive model is configured.
- **Tamper detection: 200/200 rejected (100%), target met.** 200 real signed records were issued and each presented with the worker UI's default four revealed fields (`skills`, `stats`, `summary_en`, `limitations`); all 200 unedited copies verified, then one deterministic edit per record across six categories was applied: value 34/34, digest 34/34, signature byte 33/33, issuer 33/33, expiry 33/33, anchored hash 33/33 rejected. The anchored-hash category compares the tampered on-chain hash with the record hash recomputed from `sha256(canon({payload, signature}))`, the same check the verifier's chain row performs.
- **Average revealed fields per presentation: 4.0** (the worker UI default selection, measured over the 200 tamper-harness presentations: 800 disclosed fields / 200 presentations).
- **Verification time: not measured in the frozen JSON** (`measured: false`). Spec 14 needs 5+ people new to the project verifying 3 records each; that requires external participants and cannot be done by the coding agent. The `--trials` option accepts per-participant timing lists and computes median and slowest times; fill it after the rehearsal and regenerate/update the results file. Do not treat the 60 s target as demonstrated until then.

## [ASSUMPTION]s made so far

- **Build guide missing.** `SENTINEL_BUILD_GUIDE.md` was not in the workspace; D1 follows the prototype spec only.
- **Log schema is ours** (spec 7.1 already marks it `[ASSUMPTION]`): Pydantic models with `extra="forbid"` and strict integers, so floats or numeric strings cannot enter a signed batch.
- **Hash-chain details:** `prev_hash` of an event is `b64u(sha256(canon(previous event)))`; the first event chains from `b64u(sha256(b""))`; `chain_tip` is `b64u(sha256(canon(last event)))`; `seq` must be strictly increasing in batch order and `event_id` unique.
- **`signer_kid`** for the mock source is the fixed string `rings-sim-1` (as in the spec example). Ingest verifies the batch against the configured mock source key (checked against `keys/rings_sim_p256.pem`), not by kid lookup.
- **Timestamps** are `YYYY-MM-DDTHH:MM:SSZ` strings. Timestamp check: valid format, `ended_at >= started_at`, not before 2020 or more than 5 minutes in the future, and every event inside its session's `session_start`/`session_end` bounds. Overlap is left to rule R3 (D2), not treated as tampering.
- **Generator anchor date:** timestamps sit in the 4 weeks ending `2026-12-01T18:00:00Z` so seeds are reproducible and always in the past.
- **Synthetic profiles:** ingest creates a `users` row for `u_demo_<persona>` with an obviously fictional name and college (see `sentinel/sources/synthetic.py`). Unknown `user_ref`s get the ref itself as display name.
- **Duplicate batch ids** are rejected (`DuplicateBatchError`); the API will map this to HTTP 409.
- **Schema-invalid batches** are never stored as `log_batches` rows (required columns are missing); the attempt is still written to `audit_log` with status `unverifiable`.
- **DB conventions:** all primary keys are TEXT except `findings.id` and `audit_log.id` (INTEGER autoincrement); timestamps are ISO-8601 UTC TEXT.
- **`canon.py`** additionally rejects floats, non-string keys and non-ASCII keys; the Node twin mirrors these checks.
- **CI Hardhat job** was conditional on `contracts/package.json` in D1–D3; `contracts/` now exists, so the job runs the contract tests.

D2 additions:

- **Feature definitions:** "difficulty-1 share" and "success rate" are measured over completed work events (`task_completed`, `workflow_built`, `problem_solved`); boundary and idle events carry no task difficulty. Idle share is idle-seconds over session span; overlap is seconds covered by two or more events (a sweep line counts triple overlap once).
- **Rule boundaries (spec 6.3):** R1 flags `gap_cv_milli < 150` on events with ≥20 actions, high weight over 30% of eligible events; R2 flags durations below the per-difficulty minimum, high over 20% of completed events; R3 flags a session with overlap share over 5%; R4 flags idle share over 60% or difficulty-1 share over 70% (aggregated over all consented sessions, not per session); R5 flags exact artifact-hash duplicates; R6 flags word-5-gram Jaccard ≥8000 bp (strong) or ≥6000 bp (weak); R7 flags over 40 completed events in any 60-minute window or a continuous stretch over 18 h where a "break" is a gap of more than 6 hours (the spec does not define "break"); R8 flags a claimed skill with fewer than 3 successful events or a difficulty jump of ≥3 levels within 7 days. "Over" always means strictly greater; exact boundary values are allowed.
- **R6 reference corpus:** the spec asks for "a 50-item corpus of common, generic work notes" but supplies none, so `sentinel/rules/reference_corpus.py` contains 50 invented artifacts. Tokenisation is `\w+` (Unicode), so Devanagari and other scripts tokenise safely.
- **Router resolution:** spec 6.6's table and its demo script disagree for a padded profile (R4 2000 + R6 4000 = 6000 bp deduction would be "score < 5000 -> flagged", yet the demo says padded goes to human review). Resolution: a single 4000+ finding forces `needs_review` unless the *other* findings alone reach the flagged threshold (≥5000 bp without the largest finding). A padded profile (R4 + R6) therefore lands in review; a scripted fake with several independent findings is flagged. Tuned on the dev set only; D6 revisits.
- **Review semantics:** a rejection sets the validation to `flagged` (an approval to `verified`); the router's original status is preserved as `routed_status` in the stored result, so D3's issuer can simply require `status == "verified"`. The demo reviewer is one hard-coded account (`demo-reviewer`) with no authentication, per spec 6.7.
- **Review console scope:** it shows only excerpts of artifacts cited by findings (first 500 characters, marked when truncated), never full artifacts.
- **LLM Reviewer (D5):** weights are high 1500 / medium 700 / low 0 bp, capped at 3000 bp; `inconsistent` or `uncertain` below 6000 confidence forces human review; `consistent` changes nothing. The console shows its findings under advice wording and explains why it was not used.
- **Consent details:** duplicate `session_ids` are deduplicated in caller order; expiry is inclusive (`expires_at` itself is already expired); sessions of unverifiable batches cannot be consented to.
- **Generator ids are namespaced** (`b_`, `s_`, `e_` prefixed with a per-`batch_token` derived from `sha256("sentinel:{persona}:{seed}")[:8]`), so multiple seeds of the same persona can share one database without primary-key collisions; artifact pools were widened so genuine batches stay below R6's weak threshold.

D3 additions:

- **Record lifetime** is 90 days (`RECORD_TTL_DAYS`) — the spec gives no record lifetime.
- **Decoy digests:** `_sd` holds the real field digests plus 4 decoys (spec allows 3–5), so the count of hidden fields is not revealed by `_sd` length alone. D3 had 5 hideable fields; D5 adds `summary_en` and `summary_hi|mr`, making 7 real digests + 4 decoys = 11 `_sd` entries.
- **Skill level definition:** `skills[{tag, level, events, success_bp}]` is built over completed work events carrying the tag; `level` is the highest `difficulty` among *successful* completed events (0 when the tag has no wins); `success_bp = successes * 10000 // tagged_events`. `stats` are integer aggregates over the consented sessions (`work_hours = work_s // 3600`).
- **Presentation lifetime bounds:** `ttl_minutes` is 1–10080 (one week); recorded on both the binding (`exp`) and `presentations.expires_at`. `audience` is trimmed, 1–200 characters.
- **Holder key on the backend:** the prototype's backend plays the holder wallet (same as salts), signing presentations with `keys/holder_p256.pem`; the public key is stored in the record's `cnf` and in `users.holder_jwk`. A production system would keep this key and the salts on the worker's device.
- **Limitations text** is fixed for every record (`LIMITATIONS_TEXT`) so it cannot be quietly softened when disclosed.
- **Disclosure order** is sorted by field name, so the same field set always produces the same `sdh` for a given disclosure array.
- **Revocation list** is public and includes the reason text; record status is set to `revoked` and every existing presentation fails the verifier's revocation step (the verifier checks the live list on every load).
- **D3 verifier scope:** runs steps 1–5 of spec 9.5 in the browser (issuer key, issuer signature, expiry + revocation, disclosure digests, holder binding) and shows an explicit placeholder for the on-chain row (step 6 arrives in D4). If the revocation list cannot be loaded, the revocation check fails rather than passing silently.
- **`html-to-image`** is loaded from jsDelivr at pinned version `1.11.11` for the optional PNG card download only; the link/card/QR work without it.

D4 additions:

- **`record_hash` representation:** the database/API store the 64-character lowercase hex digest without `0x`; the chain call receives `0x` + that hex as `bytes32`, and the verifier recomputes it from the presentation with `sha256(canon({payload, signature}))` (identical to Python).
- **Receipt verification implementation:** the backend uses a minimal JSON-RPC read (`eth_chainId`, `eth_getTransactionReceipt`) instead of `web3.py`; it validates the `Anchored` event for the exact record hash and configured registry, and stores the event's issuer address and block timestamp. Wrong event / random tx hash returns 400; duplicate anchor, revoked record or pending receipt returns 409; missing config/unreachable RPC returns 503.
- **Chain config precedence:** `sentinel/web/config.json` holds public chain settings (`chainId`, `rpcUrl`, `registry`, `explorer`) with empty `rpcUrl`/`registry` placeholders; non-empty environment values from `.env` override the file, while empty `.env` placeholders do not erase file values. Moving testnets is config-only.
- **Operator revocation:** for an anchored record `/issue` first sends `SentinelRegistry.revoke(recordHash)` through MetaMask and then posts the off-chain revoke with `revoke_tx`; for an unanchored record it records the off-chain revocation only. The worker wallet `/app` still revokes off-chain only. The public revocation list includes the reason and optional `revoke_tx`.
- **Verifier metadata fetch:** `/v/{id}` fetches public `GET /api/records/{id}` metadata (no salts) only to display the anchor transaction link; the verdict itself is computed from the presentation, issuer key, revocation list, chain config and registry status.
- **Verifier honesty states:** RPC unreachable, missing ethers/CDN, missing chain config or not-yet-anchored show amber, never green; a revoked on-chain record is red and overrides everything; an edited presentation fails signatures and its recomputed hash is not anchored (amber chain row).
- **Contract details:** Hardhat compiles Solidity 0.8.24 with `sources: "./"` plus a source-path filter so `SentinelRegistry.sol` sits directly in `contracts/` as in the spec layout; the deploy script refuses any chain other than Sepolia; the deployer is owner and initial issuer. The Sepolia deployment itself needs a throwaway wallet, RPC URL and test ETH in `.env` and is not performed by the test suite.
- **MetaMask/CDN dependency:** `/issue` needs MetaMask and pinned `ethers@6.15.0` from jsDelivr; without them it shows clear messages, and already-anchored records still verify in `/v/{id}` with no wallet.

D5 additions:

- **Evidence Agent token ceiling:** the spec asks for a token ceiling but gives no value; `AGENT_TOKEN_CEILING` defaults to 30000 and is estimated locally as 4 message characters per token over the agent's contents (text, function calls and tool responses). The estimate is conservative, dependency-free and identical in offline tests; exceeding it triggers the deterministic fallback.
- **Evidence Agent fallback order:** the deterministic path logs `list_consented_sessions`, one `run_rule` per rule with the consented session list, then `finalize` (status hint `fallback`); these fallback entries are outside the agent call budget and marked `phase="fallback"`. `request_llm_review` caches its result per validation run.
- **LLM Reviewer "clearly bad" skip:** `[ASSUMPTION]` "skipped for clearly bad cases" means the router already returned `flagged`. Padded cases still trigger via R6 even at score 4000; genuine seed 7 (score 8500) triggers via the band, and a `consistent` verdict changes nothing; `scripted_fake` (flagged) is skipped.
- **LLM Reviewer audit on skips:** a model call that fails or stays malformed writes one `llm.reviewed` audit row with `used=false`, attempts, response (truncated for malformed text) and error. No audit row is written when no API key is configured or the trigger does not fire.
- **Summary field layout:** `summary_hi|mr` is stored as a dict `{"hi": ..., "mr": ...}` in the signed disclosure (strings only), while `limitations` in the signed record is the fixed English scalar. The API and UI serve localized fixed Hindi/Marathi limitations from `LIMITATIONS_BY_LANG`; the fixed Hindi/Marathi limitation texts and summary templates need a native-speaker check (spec 16).
- **Summary facts/templates:** `active_hours` is the tagged completed work duration rounded to the nearest hour, half up, using integer arithmetic only. `success_pct = success_bp // 100` (integer). The deterministic fallback is a fixed two-sentence template per language listing every fact-sheet skill; English generation must be 2–3 sentences and pass the number check; each translation is number-checked independently and falls back per language. If English fails validation its template becomes the translation source. Fact-sheet numbers include `success_bp` and `success_pct`, but not the number of skills.
- **Summary endpoint errors/availability:** `available` lists the languages present in the stored disclosures (`en`, then `hi`, `mr`); a pre-D5 or partial record without the requested language returns 404 `summary_not_found`. All three languages are generated for every new record even when one language falls back to its template.
- **UI summary scope:** the `/app` summary panel displays the fixed limitations text returned by the API; the share card and verifier show only the fields the worker chose to reveal (including both hi/mr texts when `summary_hi|mr` is revealed). No new CDN scripts were added in D5.

D6 additions:

- **B1 count-only baseline** has no spec definition, so `[ASSUMPTION]` it verifies when a batch has ≥8 completed work events (`task_completed`, `workflow_built`, `problem_solved`) and flags otherwise; every synthetic persona clears 8, so B1 verifies all 1800 test cases.
- **B2 signature-only baseline** runs the existing log integrity checks (batch signature, hash chain, timestamps, artifact hashes) and verifies if all pass, else `unverifiable`; every generated batch is properly signed.
- **Gaming-detection positive class** is "gaming persona detected" where detected = `needs_review` or `flagged`; precision/recall use Wilson 95% intervals in basis points. **Validation accuracy** counts genuine reaching `verified` and gaming ending `flagged`/`needs_review` as correct. **False-positive rate** counts genuine ending `flagged` or `unverifiable` over all genuine (genuine ending `needs_review` is counted in review rate, not FPR); **review rate** is all cases ending `needs_review`; **gaming miss rate** is gaming reaching `verified`.
- **Full system human oracle:** spec 14 asks for rules + LLM + human but the evaluation cannot recruit a human reviewer; `[ASSUMPTION]` Full simulates a perfect human who resolves every `needs_review` box to `verified` for genuine personas and `flagged` for gaming personas, using the ground-truth label. This measures the ceiling of human review, not real reviewer behaviour. Full is only computed when `--llm` runs.
- **A2/Full frozen test numbers are not run.** The configured Gemini endpoint was unavailable/slow in this environment (primary 503, fallback 13–41 s per simple call), making ~900+ live calls impractical. The fake-LLM tests verify the harness logic (forced review, audit-free evaluation, human oracle) without network; the results JSON records `not_run` with the reason.
- **Tamper harness details:** 200 records are issued in an in-memory DB from one consented genuine batch at fixed `EVAL_NOW = 2026-12-29T12:00:00Z`, presented with the UI's four default fields and 60-minute TTL, and each tampering edit is deterministic from seed 2026. The anchored-hash edit is tested by recomputing the expected `sha256(canon({payload, signature}))` (same as D4) rather than calling Sepolia; the chain row itself is covered by the offline Node cross-check and contract tests.
- **Revealed fields metric** uses the four default revealed fields (`skills`, `stats`, `summary_en`, `limitations`) from the 200 tamper presentations; user-selected field counts in live demos may differ.
- **Timed verification trials:** left `measured: false` in the committed results because no external participants were available; rerun with `--trials` after the user study. The trial summarizer requires ≥5 participants with exactly 3 timings each.
- **Test-split freeze:** the committed results were generated once from commit `92cfc50` (before the results and README commits) and the test seeds were not rerun or tuned against afterwards.

## Privacy and data notes

- All logs, names, colleges and artifacts are synthetic and generated locally.
- The backend holds all demo keys and salts in the prototype; a production system would keep the holder key and salts on the worker's device.
- `records.salts_json` and the holder key belong to the worker's wallet in a real deployment; in this prototype the backend plays that wallet (spec 7.3). Presentations only ever contain the fields the worker chose to reveal plus the holder binding.

## External tools and licences (to be completed in D7)

Python runtime: FastAPI (MIT), Uvicorn (BSD-3-Clause), Pydantic / pydantic-settings (MIT), SQLAlchemy (MIT), cryptography (Apache-2.0 / BSD-3-Clause), google-genai (Apache-2.0; installed via `pip install -e ".[dev]"` from `pyproject.toml`, version 3.12.0 in the dev venv; used for the Evidence Agent, LLM Reviewer and Summary Agent calls), numpy (BSD-3-Clause), qrcode (BSD-3-Clause), web3.py (MIT). Dev: pytest (MIT), httpx (BSD-3-Clause), ruff (MIT). Front end: `html-to-image@1.11.11` (MIT, CDN script from jsDelivr, used only for the optional PNG card download; pinned exact version) and `ethers@6.15.0` (MIT, UMD build from jsDelivr, used for the read-only Sepolia registry check on `/v/{id}` and MetaMask transactions on `/issue`; pinned exact version). Contracts dev tooling (`contracts/package.json`): Hardhat 2.29.2 (MIT), `@nomicfoundation/hardhat-toolbox` 5.0.0 (MIT), ethers 6.15.0 (MIT), TypeScript 5.6.3 (Apache-2.0), ts-node 10.9.2 (MIT), chai 4.5.0 (MIT), dotenv 16.4.7 (BSD-2-Clause). Other transitive build-time libraries are pinned in `contracts/package-lock.json`; full licence inventory repeated in D7.

## Limitations

The full limitations list lives in spec section 16 and will be repeated here in D7. In short: a signature and an anchor prove integrity, issuer and time — not skill or authorship; the log source signer is simulated; thresholds are tuned on synthetic data; the LLM only escalates; Sepolia is a testnet; translations need a native-speaker check.

## Repository layout

Matches spec section 12 with the `sentinel/` package name. D1 adds `sentinel/schemas.py` and `sentinel/constants.py` for boundary models and shared protocol constants. D2 adds `sentinel/features.py`, `sentinel/consent.py`, `sentinel/validation.py`, `sentinel/review.py`, `sentinel/scoring.py`, `sentinel/router.py`, `sentinel/rules/` and `sentinel/web/` (the review console). D3 adds `sentinel/issuer.py`, `sentinel/presenter.py`, `sentinel/verifier.py` and the worker/verifier pages plus `canon.js`/`card.js` in `sentinel/web/`. D4 adds `sentinel/anchor.py`, `sentinel/web/chain.js`, `issue.html`/`issue.js`/`config.json`, and `contracts/` (`SentinelRegistry.sol`, Hardhat tests, deploy script, config). D5 adds `sentinel/orchestrator.py`, `sentinel/tools.py`, `sentinel/agent.py`, `sentinel/llm_review.py`, `sentinel/summary.py`, tests `test_orchestrator.py`, `test_agent.py`, `test_llm_review.py`, `test_summary.py`, `test_api_d5.py` plus `tests/fakes.py` and `tests/fixtures/injection_artifact.txt`. D6 adds `sentinel/eval/` (`__init__.py`, `metrics.py`, `run_eval.py`, `tamper.py`, `results/test.json`) and tests `tests/test_eval.py` and `tests/test_eval_results.py`; `sentinel/generator/personas.py` and `sentinel/sources/synthetic.py` gain the three hard-case personas. `docs/` arrives in D7.
