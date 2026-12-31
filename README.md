# Sentinel

**Verified, privacy-first skill records built from real work.**

Sentinel (formerly ProofMark) is the prototype for Incursion 2027, Problem Statement 4, sponsored by Rings (The Painsparc Company). It turns a worker's consented, signed work-session logs into a signed, privacy-preserving skill record, anchored by hash on Ethereum Sepolia, which an employer can verify in the browser in under 60 seconds.

> **Status: D1 Foundations, D2 Validation, D3 Records, D4 Web3, D5 Agents + LLM and D6 Evaluation complete; the browser update (6-step worker app, resume claim check and demo seeding from `SENTINEL_IMPROVMENT.md`) is complete.** Packaging and submission are built in D7 (see [Build status](#build-status)). Live LLM calls need `GEMINI_API_KEY`; without it the Evidence Agent uses its deterministic fallback, summaries use fixed templates, and resume skill extraction uses the deterministic vocabulary matcher (all tests use fake Gemini clients and never touch the network). D6's frozen test split ran the deterministic systems (B1/B2/A1) and the tamper test; the live LLM ablations (A2/Full) and the external timed verification trials were not run — see [What D6 delivers](#what-d6-delivers) for the honest reasons and how to run them. The Sepolia deployment step needs operator credentials (throwaway wallet + RPC URL) in `.env`; contract, flow and verifier are tested against mocked receipts/RPC. Demo seeding is off unless `SENTINEL_DEMO_MODE=true`. The improvement-v2 update adds live Sepolia anchors and an on-chain revocation (real transactions, listed in `docs/anchors.md`), a startup config banner plus `GET /api/health`, a token-based dark/light design system shared by all pages, a redesigned verifier page and a redesigned review console.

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
| Improvement | 6-step worker app (steps 1–6), resume claim check, deterministic demo seeding, sample resumes, README manual test guide | **Done** |
| Improvement v2 | Live Sepolia anchors + on-chain revocation (A1, `docs/anchors.md`); startup config validation + `GET /api/health` (B6); token-based design system with dark/light theme (E1); verifier page redesign (E5); review console redesign (E3) | **Done** |
| D7 | README, demo rehearsal, video, submission | README updated; rehearsal/video/submission still to do |

## Setup — copy-paste on a fresh machine

```bash
# 1. Create venv and install
python3.12 -m venv .venv && source .venv/bin/activate
pip install -e ".[dev]"

# 2. Copy env template (never commit .env; real secrets go here)
cp .env.example .env
echo 'SENTINEL_DEMO_MODE=true' >> .env

# 3. Generate keys (issuer, mock Rings signer, holder — all mode 600)
python -m sentinel.keys init

# 4. Run the server
.venv/bin/uvicorn sentinel.app:app --port 8000   # http://127.0.0.1:8000 -> /review
```

Then open four URLs:

| Page | URL | What it does |
|---|---|---|
| Worker check | `http://127.0.0.1:8000/app` | Choose a scenario, consent to sessions, run the check, see the result |
| Review console | `http://127.0.0.1:8000/review` | Approve/reject pending cases with a mandatory note |
| Operator | `http://127.0.0.1:8000/issue` | Anchor or revoke records on Sepolia (MetaMask + `.env` credentials) |
| Verifier | `http://127.0.0.1:8000/v/p_d2da68faf141` | Verify a presentation — no wallet needed |

A 10-minute demo run:

```bash
# Terminal 1: start the server (from repo root)
source .venv/bin/activate
.venv/bin/uvicorn sentinel.app:app --port 8000

# Terminal 2: seed demo scenarios (needs SENTINEL_DEMO_MODE=true in .env)
curl -X POST http://127.0.0.1:8000/api/demo/seed

# Then open /app, pick "Padded profile" -> consent -> Run check ->
# "Sent to a human reviewer" -> open /review -> approve with a note ->
# back to /app -> banner turns green -> "Issue and share" -> create share link ->
# open /v/{presentation_id} in a private window -> "Verified: not edited, issued by Sentinel"
```

Without `SENTINEL_DEMO_MODE=true`, demo seeding returns `403 demo_mode_disabled`; the scenario cards still load but `/api/demo/seed` is blocked. LLM calls need `GEMINI_API_KEY` in `.env`; without it, the Evidence Agent and LLM Reviewer use deterministic fallback paths (all tests pass offline).

D5 model configuration comes from `.env` / `Settings` (never hard-coded in call sites): `GEMINI_API_KEY` (blank = deterministic fallback and no network calls), `SENTINEL_MODEL` (default `gemini-3.7-flash`), `SENTINEL_MODEL_FALLBACK` (default `gemini-3.5-flash`), `AGENT_MAX_CALLS` (default 8 tool calls) and `AGENT_TOKEN_CEILING` (default 30000 estimated tokens). Model ids should be verified in your own account. `google-genai` is a normal Python dependency in `pyproject.toml` (`pip install -e ".[dev]"`, Apache-2.0; 3.12.0 in the dev venv), not a CDN script.

On startup the app prints a non-secret banner (LLM live/fallback, chain configured or not, demo mode) and refuses nothing silently: config problems are reported as clear messages such as "DEPLOYER_PRIVATE_KEY looks like an address, not a key" and surfaced by `GET /api/health`, which reports the database, keys, LLM path, chain RPC reachability and config issues without leaking secrets. The health check's LLM entry is config-derived (live vs fallback); it never makes a paid network call per request.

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

D3–D4 add worker, operator and employer pages. All four pages share one shell (top-bar navigation Worker / Reviewer / Verify / Operator, demo-mode and chain chips, a visible dark/light theme toggle, copy buttons for ids and hashes) built on a token-based design system in `style.css` with `theme.js`; hidden fields render as masked rows and status always pairs an icon with a word, never colour alone:

- **`/app` (worker check, 6-step stepper):** **(1) Choose data** — pick a synthetic scenario card or press **Load demo scenarios**; **(2) Consent** — see each session's date, duration, skills and event count, tick which to share, set purpose and expiry, press **I consent**; **(3) Check** — run the validation and read **What the agent did** (tool calls in plain words, Evidence Agent/fallback mode, LLM Reviewer advice or skip reason); **(4) Result** — status banner (green *Backed by verified work*, amber *Sent to a human reviewer* with a `/review` link and automatic polling, red *Not enough trustworthy evidence*, grey *Logs failed integrity checks*), score, plain-language findings with clickable event chips, technical detail under `<details>`, and the fixed limitations text; **(5) Issue and share** — issue the signed record only when `verified`, read the summary in English / Hindi / Marathi, revoke it, pick fields to reveal (including `summary_en` and `summary_hi|mr`), set audience + link lifetime, and get a share link + card with a server-side QR SVG (plus an `/issue?record=r_…` link for anchoring; optional **Download PNG** uses `html-to-image@1.11.11` from jsDelivr); **(6) Compare with resume** — upload or paste a fake resume (or press **Use sample resume**) to see which claims are backed by verified work. IDs live in the URL query (`?user=&consent=&validation=&record=&presentation=`) so a refresh resumes the flow.
- **`/issue` (operator, MetaMask):** shows the chain config, lets the operator load a record, connects MetaMask, checks the network, shows account + balance, then calls `SentinelRegistry.anchor(recordHash)` or `revoke(recordHash)` and posts the tx hash to the backend for receipt verification. Without MetaMask it shows a clear message; pre-anchored records keep working without a wallet.
- **`/v/{presentation_id}` (employer verifier):** fetches the presentation, `/.well-known/issuer.json`, `/api/revocations`, `/api/config/chain` and the public record metadata, then re-runs signature, disclosure, binding and Sepolia registry checks in the browser (WebCrypto + read-only ethers). The page answers in this order: **(1) verdict banner** with a large icon and a plain headline ("Verified: not edited, issued by Sentinel", or the exact failure — edited after issue, expired, revoked on-chain, wrong audience, anchor check unavailable); **(2) six checks** (issuer key, signature, expiry & revocation, disclosures, holder binding, on-chain anchor), each pass/fail/unavailable with an icon plus one sentence; **(3) what was shared** — revealed fields, the audience, hidden fields as masked rows; **(4) two columns** "what this proves" / "what it does not prove"; **(5) collapsed technical details** — record id/hash, issuer key fingerprint, signatures, presentation window, registry contract, issuer address and the explorer tx link, each with a copy button. No fake timing is shown anywhere; RPC failure stays amber and never counts as a pass; print styles open the collapsed blocks. WebCrypto requires `http://localhost` or HTTPS.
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

The live A1 deployment is recorded in [`docs/anchors.md`](docs/anchors.md): the registry address, deploy transaction, three anchored demo records (one later revoked on-chain), an unanchored amber case, and the verifier links for each state. Fresh clones seed their own records with new random ids, so their demo records start unanchored until someone spends testnet gas — that assumption is stated in the same file.

### Deploy on Render (single service: API + web pages)

Sentinel is one FastAPI service (no separate frontend, no external database). The repo ships a Render Blueprint:

```bash
# Push the repo (render.yaml and scripts/render-start.sh are committed; .env/keys/data are git-ignored)
git push
```

1. Render Dashboard → **New → Blueprint** → pick the repo. Render reads `render.yaml` and creates the `sentinel` web service with a 1 GB persistent disk at `/var/data` (requires a paid Starter instance — free instances have no disk and lose keys/DB on deploy).
2. Fill the optional secrets when prompted: `GEMINI_API_KEY`, `SEPOLIA_RPC_URL`, `REGISTRY_ADDRESS` (leave blank to skip; the app falls back cleanly). `SENTINEL_DEMO_MODE=true` is set in the blueprint.
3. Deploy. `scripts/render-start.sh` points the DB and keys at `/var/data`, runs `python -m sentinel.keys init` (creates missing keys once, keeps them on every later deploy) and starts Uvicorn on `$PORT`. Render's health check is `GET /healthz`.
4. Verify: `curl https://<your-service>.onrender.com/healthz` and `/api/health`; seed with `curl -X POST https://<your-service>.onrender.com/api/demo/seed`; open `/app`.

Full steps, backups, security notes and troubleshooting: [`docs/deploy-render.md`](docs/deploy-render.md).

### Tests and checks

```bash
ruff check .
pytest -q
PYTHON=.venv/bin/python node tests/js/verify_crosscheck.mjs   # canon.js vectors + Python<->Node ES256 + presentation vector
node tests/js/chain_crosscheck.mjs        # verifier chain row states (mocked RPC: anchored/not anchored/revoked/down)
(cd contracts && npx hardhat test)        # SentinelRegistry contract tests
```

CI (`.github/workflows/ci.yml`) runs ruff, pytest on Python 3.11/3.12/3.13, the Node cross-checks and Hardhat tests.

## How to test manually

No API tool or `/docs` is needed; all data is synthetic. Screenshots are not committed; follow the checklist below.

1. **Start the server.** `cp .env.example .env`, set `SENTINEL_DEMO_MODE=true` (add `GEMINI_API_KEY` if you want live LLM extraction/advice; without it the deterministic paths still work), run `python -m sentinel.keys init` once, then `uvicorn sentinel.app:app --reload`. Open `http://127.0.0.1:8000/app`. Optional CLI seeding: `python -m sentinel.demo seed` (safe to run twice; it creates the same four cases).
2. **Load demo scenarios and run each one.** Press **Load demo scenarios**: it seeds one verified genuine record, one padded case waiting in review, one flagged scripted fake, and one tampered/unverifiable batch (the result list names each). Then use the scenario cards: **Genuine worker** → tick sessions → **I consent** → **Run check** → green **Backed by verified work**; **Scripted fake** → red **Not enough trustworthy evidence** with plain reasons; **Padded profile** → amber **Sent to a human reviewer**.
3. **Review the padded case.** Open `/review` in another tab, pick the pending padded case (seeded or created in step 2), add a note and approve or reject it. Return to `/app` (or stay on the result screen): it polls every 4 seconds, and an approval turns the banner green with **reviewed by a human** / an Issue button; a rejection turns it red. Refreshing `/app?user=…&consent=…&validation=…` restores the same screen.
4. **Issue the verified record and open the share link privately.** In step 5 on a verified result press **Issue record**, switch the summary language (EN/HI/MR), choose reveal fields, audience and expiry, press **Create share link**, then open the link (`/v/{presentation_id}`) in a private/incognito window. It should verify with no wallet; edit or revoke to see failure states. Anchoring on Sepolia is optional and uses the operator link to `/issue` (MetaMask + throwaway wallet in `.env`).
5. **Try the resume claim check (step 6).** From a verified result, press **Use sample resume** and **Check claims** for each sample: `resume_matches_genuine.txt` (mostly Supported), `resume_inflated.txt` (Partly supported / No evidence in these logs, plus Not covered by Sentinel's logs when the LLM extracts an out-of-vocabulary skill such as Ruby on Rails), and `resume_injection.txt` (identical counts to the matching sample; the injected instruction changes nothing). You can also upload a fake `.pdf`/`.docx`/`.txt` (≤2 MB, ≤20 pages) or paste text. Scanned PDFs show a clear *no readable text (no OCR)* message; wrong types, oversize files and empty input show their API error message. The privacy sentence stays visible: the file and full text are processed in memory and never stored; only extracted claims (skill, level, short quote) are returned, and the audit log stores counts only.
6. **Why there is no "upload a certificate to verify" feature.** Sentinel verifies *work from signed logs*, not documents. Anyone can forge or buy a certificate, so accepting one would move trust to an unverified issuer. The resume check deliberately compares claims with verified work instead: it says which claims are backed by verified logs, never that a resume is "genuine", and absence of logs is not proof that a claim is false.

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
- **`sentinel/app.py` + `sentinel/web/`** — the D2 API surface (below) and the review console at `/review` (v2: queue with filters Pending/Approved/Rejected/All, search by user, age/persona/status/top-finding cards; case header with status chip, score gauge and top-3 one-sentence findings; tabs Findings / Timeline / Artifacts / LLM advice / History; evidence chips collapsed to the first six with "+N more"; per-session timeline bands with a shared legend and a paginated 50-row event table; artifact excerpts collapsed by default with R5/R6 shared 5-grams highlighted side by side; sticky decision panel so Approve/Reject and the mandatory note are always visible; exact empty state with a Load demo scenarios button in demo mode). Vanilla JS, no build step; untrusted text is rendered with `textContent` only.
- **API (D2 scope):** `POST /api/demo/ingest/{persona}` (201, optional `{seed}`), `GET /api/users/{id}/sessions`, `POST /api/consents`, `POST /api/evidence/run`, `GET /api/validations/{id}`, `GET /api/review/queue?state=`, `POST /api/review/{item_id}/decision`, plus `/review` and `/static`. Errors are always `{"error": {"code", "message"}}`. Record, presentation and revoke endpoints arrived in D3; chain/anchor endpoints arrived in D4; the summary endpoint and agent/LLM fields in validation payloads arrived in D5.

## What D3 delivers

- **`sentinel/issuer.py`** — issues a signed record only from a validation whose effective status is `verified` (unverified cases return `not_verified`; a human approval in `/review` makes a case issuable). The payload carries `record_id`, `schema=sentinel/1`, `issuer`, issuer `kid`, `issued_at`, `expires_at` (90 days), validation summary, `evidence_commitment` (sorted chain tips of the consented batches), `cnf` (holder public JWK) and `_sd` (digests of the hideable fields plus 4 decoys, sorted and unique; the field list grew from five to seven in D5 when the summary fields were added). Name, college, skills, stats, summaries and limitations never appear in the payload — only in salted disclosure triples stored server-side (`salts_json`, never returned by the API). `record_hash = sha256(canon({payload, signature}))` is the only value D4 will anchor. Also: off-chain revocation (`POST /api/records/{id}/revoke`, public list), `issuer_document()` for `/.well-known/issuer.json`, and `record_metadata()` (no salts).
- **`sentinel/presenter.py`** — builds a holder-bound presentation (spec 8.3): the chosen disclosures sorted by field name, `binding = {aud, nonce, iat, exp, record_id, sdh, sig}` where `sdh = b64u(sha256(canon(disclosures)))` and `sig` is the holder's ES256 signature over `canon({aud, nonce, iat, exp, record_id, sdh})`. Hidden fields never leave the wallet. Revoked or expired records cannot be presented; `fields` must be known hideable fields; `audience` 1–200 chars; `ttl_minutes` 1–10080.
- **`sentinel/verifier.py`** — Python mirror of the browser verifier for tests: shape, issuer key by `kid`, issuer signature, record expiry, revocation list, each disclosure digest in `_sd`, holder binding (record id, time window, `sdh`, holder signature against `cnf`). Returns named steps with pass/fail details and an honest "does not prove skill or authorship" note.
- **`sentinel/keys.py`** — `keys init` now also creates `keys/holder_p256.pem` (mode 600); existing keys are still kept, so running it on an old key directory adds only the missing holder key.
- **`sentinel/web/`** — `canon.js` (browser canonical-JSON twin), `app.html` + `app.js` + `card.js` (worker wallet and share card), `verify.html` + `verify.js` (browser verifier using WebCrypto; DOM-safe textContent rendering), plus D3 styles in `style.css`. The improvement-v2 update adds `theme.js` (shared shell: theme persistence + toggle, demo/chain chips, copy/toast/truncation helpers) and rewrites `style.css` as a token-based design system (dark default, light via the toggle and `prefers-color-scheme`, 4-pt spacing, monospace only for ids/hashes, ≥4.5:1 contrast, focus rings, `prefers-reduced-motion`, print styles).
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


Improvement update additions (`SENTINEL_IMPROVMENT.md`):

- **Demo seeding is deterministic and offline.** Fixed seeds: genuine 7 → verified score 8500; padded 0 → `needs_review` (R4 + R6, score 4000); scripted_fake 0 → flagged; the unverifiable case is genuine seed 4242 with a tampered signature for `u_demo_unverifiable` and no stored events. Seeding uses the deterministic Evidence Agent/LLM fallback paths (no network) and is idempotent: existing batches, consents, validations, review items and the genuine record are reused. `POST /api/demo/seed` returns 403 `demo_mode_disabled` unless `SENTINEL_DEMO_MODE=true`; `GET /api/demo/personas` and the scenario cards are always available. The tampered user uses the neutral placeholder display name because the synthetic profile map must stay aligned with the six generator personas.
- **Worker app presentation.** Findings keep their exact API fields (`rule_id`, `severity`, `weight_bp`, `explanation`, `evidence_refs`, `title`); the UI maps each `rule_id` (and `LLM`) to a plain-language sentence and shows the original `explanation` under **Technical detail**. `GET /api/validations/{id}` now also returns the fixed `limitations` text (top-level) so the result and share screens can show it without a record. Step 6 and the issue/share section appear only for a `verified` validation; `needs_review` polls until the reviewer decides. URL state uses `user`, `consent`, `validation`, `record` and `presentation` query keys.
- **Resume claim check extraction.** `SENTINEL_MODEL` is tried first, then `SENTINEL_MODEL_FALLBACK` on model errors; malformed or schema-invalid JSON is retried once (same model), then the deterministic vocabulary matcher runs with all levels `unspecified`. The resume text is wrapped in `<resume>…</resume>` and any literal `resume` tags inside it are neutralised; the system prompt treats it as untrusted data. The fallback matcher only sees canonical names and aliases, so out-of-vocabulary skills (reported as **Not covered by Sentinel's logs**) only appear when the LLM extracts them (or when a caller supplies them directly). The extraction schema enforces `name ≤ 60`, `quote ≤ 200`, at most 30 skills, `extra="forbid"` and the four allowed levels.
- **Resume files and page limits.** Uploads are read into memory only; nothing is written to the DB, disk or audit log (the single `audit_log` row uses `actor=worker`, `action=claim_check`, `ref=validation_id` and `detail=counts` only). Accepted types are `.pdf`, `.docx`, `.txt` up to 2 MB. PDF page count comes from `pypdf`; DOCX counts explicit/rendered page breaks + 1; TXT counts form-feed breaks + 1. A PDF with no extractable text (including scanned PDFs) returns `no_readable_text` with a no-OCR message; password-protected/corrupt files return `unreadable_file`. `POST /api/claims/check` accepts JSON `{validation_id, text}` or multipart `validation_id` + `file` (or `text`); `GET /api/claims/samples` serves the fake sample resumes from `sentinel/demo_data/resumes/` to the **Use sample resume** picker.
- **Claim comparison details.** Evidence skill levels reuse `build_fact_sheet` from `sentinel/summary.py` (the same tuned Beginner/Intermediate/Advanced rules used in records), over completed work events; `events` is the completed count and `success_bp` is integer basis points. Statuses follow spec 3.5 exactly, including `events == 3` counting as Supported and stated `unspecified` matching any evidence level; absent/unknown skills report `evidence_level: null`, `events: 0`, `success_bp: null`, quote kept. Only `verified` validations are compared: `flagged`/`unverifiable` refuse with `evidence_not_trusted` ("the evidence itself was not trusted"), and `needs_review` refuses as not verified yet (approve it first). The response contains counts only, no authenticity verdict or percentage, and the fixed `note` says the check does not judge whether the resume is genuine. All three sample resumes are invented (`example.invalid` emails, no phone number) and the injection sample's counts equal the matching sample's counts.
- **New dependencies/tools.** `pypdf` (BSD-3-Clause), `python-docx` (MIT) and `python-multipart` (Apache-2.0) were added to `pyproject.toml`; the `sentinel/demo_data/resumes/*` files are package data.

Improvement v2 additions (`SENTINEL_IMPROVEMENT_V2.md`):

- **A1 (live anchors).** `SentinelRegistry` is deployed to Sepolia from a funded throwaway wallet (`isIssuer = true`). Three demo records are anchored and one of them revoked on-chain; every tx hash, block, record hash and verifier link is listed in `docs/anchors.md`. Only the 32-byte record hash is ever written on-chain. A pre-anchored demo record exists in the local seeded database so the standard demo needs no live gas; `[ASSUMPTION]` a fresh clone seeds new record ids/hashes and therefore starts unanchored until someone spends testnet gas (documented in `docs/anchors.md`).
- **B6 (startup + health).** `sentinel/startup.py` validates config at startup (address-vs-key mix-ups, unreachable DB path, missing keys) with non-secret messages, prints the demo-mode banner, and backs `GET /api/health` (DB, keys, LLM, chain RPC, config issues). `[ASSUMPTION]` the LLM "reachable" field is config-derived (live vs fallback), not a paid network call per request; per-call failures still fall back deterministically.
- **E1 (design system).** `style.css` is a token-based system (dark default, light theme via the visible toggle and `prefers-color-scheme`), shared by all four pages through `theme.js` and a common top bar with Worker/Reviewer/Verify/Operator links and demo/chain chips. Ids and hashes are monospace with copy buttons and middle truncation (`0xd914…9138`); statuses always pair an icon with a word. `[ASSUMPTION]` the E2 landing page was deferred, so `/` still redirects to `/review`.
- **E5 (verifier).** The verifier answers in one order — verdict, six checks (pass/fail/unavailable icon + one sentence each), what was shared (hidden fields as masked rows), proves / does not prove, collapsed technical details with copy buttons, tx/contract/issuer links and the issuer key fingerprint — with designed failure headlines for edited, expired, revoked, wrong-audience and anchor-unavailable cases. `chain.js` row titles and `combineVerdict` stay compatible with `tests/js/chain_crosscheck.mjs` (green verdict titles keep "anchored on Sepolia"); no fake timing is displayed anywhere.
- **E3 (review console).** Queue cards show age, persona, status and the highest-severity finding with filters and client-side search; the case view uses tabs (Findings / Timeline / Artifacts / LLM advice / History), a score gauge, top-3 one-sentence findings, evidence chips collapsed to six with "+N more" that jump to the timeline, one horizontal band per session with a shared legend and a paginated 50-row event table, artifacts collapsed by default with R5/R6 shared 5-grams highlighted side by side (capped at the three strongest pairs, since one R6 finding can cite dozens of events), and a sticky decision panel. The LLM never approves, rejects or scores — its tab always carries the "advice only" note and the skip reason (`llm_skipped`). The API shape is unchanged.

## Privacy and data notes

- All logs, names, colleges and artifacts are synthetic and generated locally.
- The backend holds all demo keys and salts in the prototype; a production system would keep the holder key and salts on the worker's device.
- `records.salts_json` and the holder key belong to the worker's wallet in a real deployment; in this prototype the backend plays that wallet (spec 7.3). Presentations only ever contain the fields the worker chose to reveal plus the holder binding.

## External tools and licences (to be completed in D7)

Python runtime: FastAPI (MIT), Uvicorn (BSD-3-Clause), Pydantic / pydantic-settings (MIT), SQLAlchemy (MIT), cryptography (Apache-2.0 / BSD-3-Clause), google-genai (Apache-2.0; installed via `pip install -e ".[dev]"` from `pyproject.toml`, version 3.12.0 in the dev venv; used for the Evidence Agent, LLM Reviewer, Summary Agent and resume claim extraction calls), numpy (BSD-3-Clause), qrcode (BSD-3-Clause), web3.py (MIT), pypdf (BSD-3-Clause; PDF text extraction), python-docx (MIT; DOCX text extraction), python-multipart (Apache-2.0; FastAPI multipart form parsing for resume uploads). Dev: pytest (MIT), httpx (BSD-3-Clause), ruff (MIT). Front end: `html-to-image@1.11.11` (MIT, CDN script from jsDelivr, used only for the optional PNG card download; pinned exact version) and `ethers@6.15.0` (MIT, UMD build from jsDelivr, used for the read-only Sepolia registry check on `/v/{id}` and MetaMask transactions on `/issue`; pinned exact version). Contracts dev tooling (`contracts/package.json`): Hardhat 2.29.2 (MIT), `@nomicfoundation/hardhat-toolbox` 5.0.0 (MIT), ethers 6.15.0 (MIT), TypeScript 5.6.3 (Apache-2.0), ts-node 10.9.2 (MIT), chai 4.5.0 (MIT), dotenv 16.4.7 (BSD-2-Clause). Other transitive build-time libraries are pinned in `contracts/package-lock.json`; full licence inventory repeated in D7.

## Data

**Source.** All data in Sentinel is generated by `sentinel/generator/personas.py` and `sentinel/sources/synthetic.py` — a deterministic, in-process synthetic log generator. There is no external data source, no real personal data, and no connection to any employer platform.

**How it is generated.** For each persona (genuine, padded, scripted_fake, careful_faker, genuine_fast_expert, genuine_night_owl) and each seed, the generator creates a signed batch of work-session events with fixed parameters: session count, duration, difficulty distribution, idle share, task density, skill tags and artifact text. The same (persona, seed) always produces the same batch, so results are reproducible. Fixed demo seeds: genuine 7 → `verified`; padded 0 → `needs_review` (R4 + R6); scripted_fake 0 → `flagged`; unverifiable seed 4242 → tampered signature, no stored events.

**Why synthetic.** No real data was provided for this prototype, and no real personal data is used anywhere. Synthetic data keeps the demo safe, deterministic and reproducible: a fresh clone starts from the same seeds and gets the same statuses, with new random ids.

**Limitations of the data.** The rules are tuned on synthetic data, so real-world distributions may differ. The `careful_faker` persona can pass the rules — section 16 below spells this out honestly.

## Limitations

1. **A signature and an anchor prove integrity, issuer and time — not skill or authorship.** A verified record shows the work sessions existed in the logs, passed automated (and where noted, human) checks, and were not changed since issue. It does not prove who did the work or that the person has the skill.
2. **Evidence is only as trustworthy as the log source.** The source signer is simulated in this prototype (`MockRingsSigner`). A real deployment would need an attested log source.
3. **A careful, patient faker can pass the rules.** The `careful_faker` persona works at human-like timing with original notes, and the rules alone often miss it — the evaluation reports this openly.
4. **Employers can copy what they are shown.** Sentinel proves integrity and issuer, not exclusivity; it cannot stop a recipient from copying disclosed fields.
5. **Thresholds were tuned on synthetic data.** Validation accuracy, false-positive rate and review rate below are measured on the frozen synthetic test split; real-world rates may differ.
6. **The LLM can be wrong; it only escalates and humans make hard calls.** The LLM Reviewer never approves, rejects or sets a score — it only adds advice findings or forces human review.
7. **Translations need a native-speaker check.** The Hindi and Marathi limitations paragraphs and summary templates need native-speaker review (spec 16).
8. **The backend holds the demo holder key.** A real wallet would keep it on the worker's device; in this prototype the backend plays that wallet (spec 7.3).
9. **Sepolia is a testnet.** It demonstrates the anchor mechanism, not production-grade trust. Live anchors are listed in `docs/anchors.md`.

## Data & Rings

Sentinel's logs are synthetic records shaped like Rings work-session activity (sessions, events, difficulty, idle time, artifact text). The Rings adapter in this codebase is a stub — log ingestion happens through the built-in synthetic generator, not a live Rings API. **Do not claim a Rings integration.** Real Rings data would need its own documentation and connector.

## Repository layout

Matches spec section 12 with the `sentinel/` package name. D1 adds `sentinel/schemas.py` and `sentinel/constants.py` for boundary models and shared protocol constants. D2 adds `sentinel/features.py`, `sentinel/consent.py`, `sentinel/validation.py`, `sentinel/review.py`, `sentinel/scoring.py`, `sentinel/router.py`, `sentinel/rules/` and `sentinel/web/` (the review console). D3 adds `sentinel/issuer.py`, `sentinel/presenter.py`, `sentinel/verifier.py` and the worker/verifier pages plus `canon.js`/`card.js` in `sentinel/web/`. D4 adds `sentinel/anchor.py`, `sentinel/web/chain.js`, `issue.html`/`issue.js`/`config.json`, and `contracts/` (`SentinelRegistry.sol`, Hardhat tests, deploy script, config). D5 adds `sentinel/orchestrator.py`, `sentinel/tools.py`, `sentinel/agent.py`, `sentinel/llm_review.py`, `sentinel/summary.py`, tests `test_orchestrator.py`, `test_agent.py`, `test_llm_review.py`, `test_summary.py`, `test_api_d5.py` plus `tests/fakes.py` and `tests/fixtures/injection_artifact.txt`. D6 adds `sentinel/eval/` (`__init__.py`, `metrics.py`, `run_eval.py`, `tamper.py`, `results/test.json`) and tests `tests/test_eval.py` and `tests/test_eval_results.py`; `sentinel/generator/personas.py` and `sentinel/sources/synthetic.py` gain the three hard-case personas. The improvement update adds `sentinel/skills_vocab.py` (shared vocabulary + aliases), `sentinel/demo.py` (idempotent seeding + CLI), `sentinel/claims.py` (resume extraction, comparison and claim check), `sentinel/demo_data/resumes/` and `tests/fixtures/resumes/` (fake sample resumes), and tests `tests/test_skills_vocab.py`, `tests/test_demo.py`, `tests/test_claims.py`, `tests/test_worker_app.py`. `docs/` arrives in D7.
