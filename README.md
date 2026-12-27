# Sentinel

**Verified, privacy-first skill records built from real work.**

Sentinel (formerly ProofMark) is the prototype for Incursion 2027, Problem Statement 4, sponsored by Rings (The Painsparc Company). It turns a worker's consented, signed work-session logs into a signed, privacy-preserving skill record, anchored by hash on Ethereum Sepolia, which an employer can verify in the browser in under 60 seconds.

> **Status: D1 Foundations and D2 Validation complete.** Records, Web3, agents, evaluation and packaging are built in later phases (see [Build status](#build-status)).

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
- **Agents propose, code decides.** Not exercised yet (D5), but the boundaries exist: the mock signer signs log batches; validation will sign records only for accepted results.
- **No floats** in anything hashed or signed. Canonical JSON rejects floats, Python and JS.
- **Only a 32-byte record hash goes on-chain** (D4). Never names, colleges, disclosures, salts, logs or summaries.

## Build status

| Phase | Scope | Status |
|---|---|---|
| D1 | Repo, CI, lint; canonical JSON + shared vectors (Python + Node); crypto; keys; DB; generator v1 + mock Rings signer; ingest + integrity checks | **Done** |
| D2 | Features; rules R1–R8; scoring + router; consent; validation pipeline; review queue + console v1; API (validation path) | **Done** |
| D3 | Record builder; selective disclosure; holder-bound presentations; verifier page; card + QR; expiry + revocation | Not started |
| D4 | `SentinelRegistry.sol` + Hardhat tests; Sepolia deploy; `/issue` + MetaMask; anchor API with receipt check; verifier chain row | Not started |
| D5 | Evidence agent + deterministic fallback; LLM reviewer + injection fixture; Summary Agent (EN + HI/MR) | Not started |
| D6 | Hard-case personas; tune on dev; one frozen run on test; baselines + ablations; timed verification trials | Not started |
| D7 | README, demo rehearsal, video, submission | Not started |

## Setup

```bash
python3.12 -m venv .venv && source .venv/bin/activate
pip install -e ".[dev]"
cp .env.example .env                      # fill values; never commit .env
python -m sentinel.keys init              # keys/issuer_p256.pem + keys/rings_sim_p256.pem, mode 600
```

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

### Run the review console (D2)

```bash
python -m sentinel.keys init               # once; keys stay out of git
uvicorn sentinel.app:app --reload          # http://127.0.0.1:8000 -> /review
```

`POST /api/demo/ingest/{persona}` loads one synthetic batch per call; without a `seed` it picks the lowest seed not yet stored, so repeated calls keep adding data. Then: `POST /api/consents` -> `POST /api/evidence/run` -> watch the queue at `/review`, approve or reject with a note.

### Tests and checks

```bash
ruff check .
pytest -q
node tests/js/verify_crosscheck.mjs       # canonical JSON vectors + Python<->Node WebCrypto ES256
```

CI (`.github/workflows/ci.yml`) runs ruff, pytest on Python 3.11/3.12/3.13, the Node cross-check and Hardhat tests. [ASSUMPTION] The Hardhat job skips itself until `contracts/package.json` exists (D4).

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
- **`sentinel/scoring.py`** — score = 10000 − capped deduction. Rule weights sum directly; the LLM reviewer (D5) will contribute high 1500 / medium 700 / low 0 bp, capped at 3000 bp total; the total deduction is capped at 10000 bp.
- **`sentinel/router.py`** — maps integrity + score + findings to `verified`, `needs_review`, `flagged` or `unverifiable`, with plain-word reasons (spec 6.6, plus the documented padded-profile resolution below).
- **`sentinel/consent.py`** — the worker records which of their verified sessions may be validated, for what purpose, for how long (1–365 days). The validation pipeline reads nothing outside `consent.session_ids`.
- **`sentinel/validation.py`** — the deterministic pipeline: consent active -> events of consented sessions -> rules -> score -> route -> stored Validation + Findings, and a ReviewItem when a human must look. The stored result carries score breakdown, per-rule numbers, per-session timelines, cited artifact excerpts (≤500 chars) and route reasons.
- **`sentinel/review.py`** — the queue (pending/approved/rejected, oldest first, with age, score and findings) and decisions: **Approve** makes the validation `verified`, **Reject** makes it `flagged`; both require a note and are audited.
- **`sentinel/app.py` + `sentinel/web/`** — the D2 API surface (below) and the review console v1 at `/review` (queue tabs, case view with findings and evidence chips, per-session timeline lanes, artifact excerpts, numbers behind each rule, decision form). Vanilla JS, no build step; untrusted text is rendered with `textContent` only.
- **API (D2 scope):** `POST /api/demo/ingest/{persona}` (201, optional `{seed}`), `GET /api/users/{id}/sessions`, `POST /api/consents`, `POST /api/evidence/run`, `GET /api/validations/{id}`, `GET /api/review/queue?state=`, `POST /api/review/{item_id}/decision`, plus `/review` and `/static`. Errors are always `{"error": {"code", "message"}}`. Record, presentation, summary, revoke and chain endpoints arrive in D3/D4.

### Development-set status (seeds 0–99, 100 batches per persona)

| Persona | Router status | Score | Rules triggered |
|---|---|---|---|
| `genuine` | 100/100 `verified` | 8500 | R8 only (1500) |
| `padded` | 100/100 `needs_review` | 4000 | R4 (2000) + R6 (4000) |
| `scripted_fake` | 100/100 `flagged` | 0 | R1, R2, R4, R6, R7 |

Dev seeds 0–99 exist for tuning only; test seeds 1000+ stay frozen for D6. The LLM row is absent everywhere because the LLM Reviewer arrives in D5.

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
- **CI Hardhat job** is conditional on `contracts/package.json` until D4 adds the contract.

D2 additions:

- **Feature definitions:** "difficulty-1 share" and "success rate" are measured over completed work events (`task_completed`, `workflow_built`, `problem_solved`); boundary and idle events carry no task difficulty. Idle share is idle-seconds over session span; overlap is seconds covered by two or more events (a sweep line counts triple overlap once).
- **Rule boundaries (spec 6.3):** R1 flags `gap_cv_milli < 150` on events with ≥20 actions, high weight over 30% of eligible events; R2 flags durations below the per-difficulty minimum, high over 20% of completed events; R3 flags a session with overlap share over 5%; R4 flags idle share over 60% or difficulty-1 share over 70% (aggregated over all consented sessions, not per session); R5 flags exact artifact-hash duplicates; R6 flags word-5-gram Jaccard ≥8000 bp (strong) or ≥6000 bp (weak); R7 flags over 40 completed events in any 60-minute window or a continuous stretch over 18 h where a "break" is a gap of more than 6 hours (the spec does not define "break"); R8 flags a claimed skill with fewer than 3 successful events or a difficulty jump of ≥3 levels within 7 days. "Over" always means strictly greater; exact boundary values are allowed.
- **R6 reference corpus:** the spec asks for "a 50-item corpus of common, generic work notes" but supplies none, so `sentinel/rules/reference_corpus.py` contains 50 invented artifacts. Tokenisation is `\w+` (Unicode), so Devanagari and other scripts tokenise safely.
- **Router resolution:** spec 6.6's table and its demo script disagree for a padded profile (R4 2000 + R6 4000 = 6000 bp deduction would be "score < 5000 -> flagged", yet the demo says padded goes to human review). Resolution: a single 4000+ finding forces `needs_review` unless the *other* findings alone reach the flagged threshold (≥5000 bp without the largest finding). A padded profile (R4 + R6) therefore lands in review; a scripted fake with several independent findings is flagged. Tuned on the dev set only; D6 revisits.
- **Review semantics:** a rejection sets the validation to `flagged` (an approval to `verified`); the router's original status is preserved as `routed_status` in the stored result, so D3's issuer can simply require `status == "verified"`. The demo reviewer is one hard-coded account (`demo-reviewer`) with no authentication, per spec 6.7.
- **Review console scope:** it shows only excerpts of artifacts cited by findings (first 500 characters, marked when truncated), never full artifacts.
- **LLM weights are implemented but unused** (D5): the console shows an explicit "Not run" notice until then.
- **Consent details:** duplicate `session_ids` are deduplicated in caller order; expiry is inclusive (`expires_at` itself is already expired); sessions of unverifiable batches cannot be consented to.
- **Generator ids are namespaced** (`b_`, `s_`, `e_` prefixed with a per-`batch_token` derived from `sha256("sentinel:{persona}:{seed}")[:8]`), so multiple seeds of the same persona can share one database without primary-key collisions; artifact pools were widened so genuine batches stay below R6's weak threshold.

## Privacy and data notes

- All logs, names, colleges and artifacts are synthetic and generated locally.
- The backend holds all demo keys and salts in the prototype; a production system would keep the holder key and salts on the worker's device.
- `records.salts_json` will belong to the worker's wallet; in this prototype the backend plays that wallet (to be repeated in the final README, per spec 7.3).

## External tools and licences (to be completed in D7)

Python runtime: FastAPI (MIT), Uvicorn (BSD-3-Clause), Pydantic / pydantic-settings (MIT), SQLAlchemy (MIT), cryptography (Apache-2.0 / BSD-3-Clause), google-genai (Apache-2.0), numpy (BSD-3-Clause), qrcode (BSD-3-Clause), web3.py (MIT). Dev: pytest (MIT), httpx (BSD-3-Clause), ruff (MIT). Node, Hardhat, ethers and other front-end libraries are added in D3/D4 and will be listed with pinned versions and licences in D7.

## Limitations

The full limitations list lives in spec section 16 and will be repeated here in D7. In short: a signature and an anchor prove integrity, issuer and time — not skill or authorship; the log source signer is simulated; thresholds are tuned on synthetic data; the LLM only escalates; Sepolia is a testnet; translations need a native-speaker check.

## Repository layout

Matches spec section 12 with the `sentinel/` package name. D1 adds `sentinel/schemas.py` and `sentinel/constants.py` for boundary models and shared protocol constants. D2 adds `sentinel/features.py`, `sentinel/consent.py`, `sentinel/validation.py`, `sentinel/review.py`, `sentinel/scoring.py`, `sentinel/router.py`, `sentinel/rules/` and `sentinel/web/` (the review console). `sentinel/eval/`, `contracts/`, `docs/` and later modules arrive in their phases.
