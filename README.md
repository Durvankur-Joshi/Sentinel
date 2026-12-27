# Sentinel

**Verified, privacy-first skill records built from real work.**

Sentinel (formerly ProofMark) is the prototype for Incursion 2027, Problem Statement 4, sponsored by Rings (The Painsparc Company). It turns a worker's consented, signed work-session logs into a signed, privacy-preserving skill record, anchored by hash on Ethereum Sepolia, which an employer can verify in the browser in under 60 seconds.

> **Status: D1 Foundations complete.** Validation rules, records, Web3, agents, evaluation and packaging are built in later phases (see [Build status](#build-status)).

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
| D2 | Features; rules R1–R8; scoring + router; review queue + console v1 | Not started |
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

## Privacy and data notes

- All logs, names, colleges and artifacts are synthetic and generated locally.
- The backend holds all demo keys and salts in the prototype; a production system would keep the holder key and salts on the worker's device.
- `records.salts_json` will belong to the worker's wallet; in this prototype the backend plays that wallet (to be repeated in the final README, per spec 7.3).

## External tools and licences (to be completed in D7)

Python runtime: FastAPI (MIT), Uvicorn (BSD-3-Clause), Pydantic / pydantic-settings (MIT), SQLAlchemy (MIT), cryptography (Apache-2.0 / BSD-3-Clause), google-genai (Apache-2.0), numpy (BSD-3-Clause), qrcode (BSD-3-Clause), web3.py (MIT). Dev: pytest (MIT), httpx (BSD-3-Clause), ruff (MIT). Node, Hardhat, ethers and other front-end libraries are added in D3/D4 and will be listed with pinned versions and licences in D7.

## Limitations

The full limitations list lives in spec section 16 and will be repeated here in D7. In short: a signature and an anchor prove integrity, issuer and time — not skill or authorship; the log source signer is simulated; thresholds are tuned on synthetic data; the LLM only escalates; Sepolia is a testnet; translations need a native-speaker check.

## Repository layout

Matches spec section 12 with the `sentinel/` package name. D1 adds `sentinel/schemas.py` and `sentinel/constants.py` for boundary models and shared protocol constants; `sentinel/web/`, `sentinel/eval/`, `contracts/`, `docs/` and later modules arrive in their phases.
