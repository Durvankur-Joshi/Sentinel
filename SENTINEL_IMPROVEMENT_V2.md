# Sentinel: Improvement List V2 (structure, weak points, UI)

**Deadline:** 31 December, 11:59 PM IST. Work in priority order. **P0** = must finish (submission blockers or judged items), **P1** = should finish, **P2** = only if time remains.

**How to use this file:** give it to the coding agent with `SENTINEL_PROTOTYPE_SPEC.md`. Rules from the spec still apply: agents propose and code decides, synthetic data only, testnet only, no secrets in the repo, no floats in anything hashed or signed. For every item: make the change, add or update tests, run `ruff` and the full test suite, commit, report.

> Items marked **(verify)** are things the agent must check in the code first, because they were inferred rather than confirmed.

---

## A. P0: submission blockers

### A1. Real Sepolia anchor, recorded
- **Problem:** anchoring and revocation are tested only against mocked chain responses; nothing live has been shown.
- **Do:** with a funded throwaway wallet that `isIssuer` on the deployed registry, anchor at least 3 records live (verified genuine, one to revoke, one spare). Revoke one on-chain. Save the tx links in `docs/anchors.md`.
- **Accept:** `/v/{id}` shows the on-chain row green for an anchored record, red "Revoked on-chain" for the revoked one, and amber "Signed but not anchored" for an unanchored one. Pre-anchor the demo record so the demo never depends on live gas.

### A2. Required metrics, complete and honest
- **Problem:** the PS requires validation accuracy, false positives, verification time and fields disclosed. Live-LLM ablations (A2/Full) and external timed trials were not run.
- **Do:**
  1. Run the live-LLM ablations once on the frozen test split (needs a working `GEMINI_API_KEY`), commit results JSON with commit hash and `RULES_VERSION`.
  2. Time 5+ people who have never seen the project: each opens 3 links and states "genuine or edited, and what does it prove". Record times in `docs/verification_trials.md` (median, slowest). Friends and classmates are fine.
  3. Add a results table to the README with baselines B1/B2, ablations, hard cases and the careful faker.
- **Accept:** README table matches the committed JSON. Report unflattering numbers as they are.

### A3. README: Data, Limitations, Setup (organiser rule 1)
- **Add a "Data" section:** source (our generator), how it is generated (personas, seeds, parameters), why synthetic (no data provided, no real personal data), limitations (tuned on synthetic data, careful faker can pass, mock signer).
- **Add the full Limitations list** from spec section 16 (replace "will be repeated in D7").
- **Add "Rings" paragraph:** logs are synthetic and shaped like Rings work-session activity; the Rings adapter is a stub; real Rings data would need its documentation. Do not claim a Rings integration.
- **Setup:** one copy-paste block that works on a fresh machine, including `SENTINEL_DEMO_MODE=true`, `keys init`, and the URLs of `/app`, `/review`, `/issue`, `/v/{id}`.
- **Accept:** someone else can clone and run the demo in 10 minutes following only the README.

### A4. Demo video and links
- 3 to 5 minutes, following the must-show list: genuine card passes, edited card fails, fake flagged, uncertain case reaches a reviewer, outsider verifies in under 60 s, hide then reveal name/college to one employer only, metrics, trusted evidence sources and limitations.
- Check every link (repo, video, live demo if any) in a private window.
- Fill the Unstop form: description, tech stack, features.

### A5. Hindi / Marathi review
- **Problem:** fixed limitations text and summary templates have no native-speaker check.
- **Do:** get a fluent speaker to review. If not possible, ship Hindi only and label the translation "machine-generated, not yet reviewed" on screen and in the README.

---

## B. P0/P1: structure and code quality

The repo layout follows the spec, but a few files have grown large (**verify** sizes): `sentinel/app.py` holds all API routes in one file (about 34 KB), `sentinel/web/app.js` is about 53 KB, and the README is about 63 KB.

### B1. Split API routes into routers (P1)
- Create `sentinel/api/` with `demo.py`, `consents.py`, `validations.py`, `review.py`, `records.py`, `presentations.py`, `claims.py`, `chain.py`, `config.py`, and keep `app.py` for app creation, middleware, error handlers and static mounts.
- Shared dependencies (db session, settings) in `sentinel/api/deps.py`.
- **Accept:** no behaviour change, all existing tests pass unchanged, `app.py` under about 150 lines.

### B2. Split front-end JavaScript into modules (P1)
- `web/js/` with `api.js` (fetch wrapper + error shape), `state.js` (URL-query state), `steps/*.js` (one per worker step), `components/*.js` (findings list, status banner, evidence chips, timeline, stepper), `format.js` (dates, numbers, bp to %), `i18n.js`.
- Use native ES modules (`<script type="module">`), still no build step.
- **Accept:** no file over about 300 lines, behaviour identical, existing UI tests pass.

### B3. One shared CSS design system (P1)
- `web/css/tokens.css` (colours, spacing, radii, type scale), `base.css`, `components.css`. Remove duplicated styles between pages. See section E.

### B4. Consistent naming and docs (P1)
- Rename `SENTINEL_IMPROVMENT.md` to `SENTINEL_IMPROVEMENTS.md` (typo) and update links.
- Add the missing `SENTINEL_BUILD_GUIDE.md` or remove references to it.
- Move per-phase "What D1 delivers..." README history into `docs/BUILD_LOG.md`; keep the README short: what it is, demo, setup, architecture diagram, results, limitations.
- Add `docs/architecture.md` with the four-column architecture diagram and the evidence-chain table.

### B5. Error and logging hygiene (P1)
- One error shape everywhere: `{"error": {"code", "message"}}`. Check every route and the front-end fetch wrapper.
- Structured logging (decision + reason), no secrets or resume text in logs. Add a test that logs contain no resume text and no keys.
- Remove dead code, TODOs and unused imports (`ruff` with `F401`, `F841`).

### B6. Config validation at start-up (P1)
- On start, validate `.env`: key lengths, `REGISTRY_ADDRESS` format, chain id, model ids present. Show clear messages ("DEPLOYER_PRIVATE_KEY looks like an address, not a key"). In demo mode print a start-up banner listing enabled features (LLM live or fallback, chain configured or not).
- Add `GET /api/health` returning status of DB, keys, LLM (reachable or fallback), chain RPC (reachable or not).

### B7. CI (P1)
- Workflow runs `ruff`, `pytest`, Node cross-check, `hardhat test`, and a smoke test that boots the app and requests `/app`, `/review`, `/issue` and `/api/health`. Badge in README.

---

## C. P1: product and evaluation weak points

### C1. Rings framing and adapter readiness
- Keep `RingsSource` as the seam, but add a documented **schema mapping table** (`docs/rings_mapping.md`): our event types versus what Rings could export, with the open questions (does Rings sign, which timestamps exist, what is a session). Mark each row `[ASSUMPTION]`.
- Ask organisers (Parth Kharat) whether the Rings documentation or an access code is coming; update the mapping when it arrives.

### C2. AI provider fit
- The PS lists "any AI provider supported by Rings, or a local model through Ollama or LM Studio". Check Gemini is acceptable.
- Add an optional **local-model provider** behind the same interface (Ollama), selected by `SENTINEL_LLM_PROVIDER=gemini|ollama|none`. Deterministic fallback stays the default when no provider is reachable.
- **Accept:** switching provider changes no scoring logic; tests use fake clients.

### C3. Careful-faker honesty
- The careful faker can pass rule-only checks. Make this visible in the README results and the demo, plus one concrete mitigation implemented (for example: a cross-session consistency rule on skill progression, or reviewer sampling of `verified` cases at a fixed rate) with its measured effect.

### C4. Evidence sources trusted (a PS requirement)
- Add a one-screen "What Sentinel trusts" panel (also in README): signed log batches (trusted only to the degree the source is trusted), our rules, human review, issuer signature, chain anchor, and what is **not** trusted (resume text, self-declared skills, artifact text instructions).

### C5. Bonus items (P2)
- **Story-style summary:** a shareable weekly or yearly card (facts computed by code, LLM paraphrase only, same number check).
- **Employer-side skill search** over consenting profiles: filter by demonstrated skill and level only; the API must have no college parameter at all; test that college cannot be queried.

### C6. Review workflow polish (P1)
- Show a plain explanation of why the automated score and the final human-approved status differ ("Automated score 40.00%; approved by a human on <date>").
- Show reviewer-decision history and the note on the record's verification page (not the private note text, only "reviewed by a human").

---

## D. P1: security and privacy gaps to close or state

| Item | Action |
|---|---|
| Demo reviewer has no real auth | Keep, but gate `/review` and `/issue` behind `SENTINEL_DEMO_MODE` and say so on the pages |
| Backend holds the holder key | State it in README and on the share screen footnote; stretch: move to a browser-held key |
| Secrets pasted into chat or screenshots | Rotate Gemini key and RPC URL (they were shared); confirm `.env`, `keys/`, `data/*.db` are git-ignored; add a pre-commit secret scan |
| Over-large evidence lists leak little but clutter | Truncate (see E3) |
| Resume handling | Re-check that no resume text or file reaches DB, logs or audit; test exists, keep it green |
| Rate limiting on public endpoints | Add simple per-IP limits on `/api/claims/check`, `/api/presentations/*`, `/api/demo/*` |
| Presentation expiry and revocation | Add visible countdown on the share screen and show "expired" and "revoked" states clearly on the verifier |

---

## E. UI redesign (the "better UI" request)

**Goal:** one coherent product, judge-friendly in 60 seconds, readable by non-technical people, visually matching the hackathon theme (dark green and gold) without hurting readability.

### E1. Design system (P0 for look and feel)
- **Palette (tokens):** background `#071416`, surface `#0D1F1B`, surface-2 `#112720`, border `#274034`, text `#ECE8D8`, muted `#A3B0A2`, primary green `#5DBB63`, deep green `#13400C`, gold `#E0B84C`. Status colours: verified green, needs review amber `#E0B84C`, flagged red `#E5645A`, unverifiable grey `#8A948A`. Also a light theme via `prefers-color-scheme`, and a visible theme toggle.
- **Type:** system UI sans for body, one heading weight scale (display 32, h2 24, h3 18, body 16, small 14). Monospace only for ids and hashes, always with copy buttons and truncation (`0xd914…9138`).
- **Spacing and radii:** 4-pt scale, cards 12 px radius, consistent shadows or borders.
- **Components:** status chip, banner, card, stepper, evidence chip, data table, toast, empty state, skeleton loader, copy button, tooltip.
- **Accessibility:** contrast at least 4.5:1, visible focus rings, status never conveyed by colour alone (icon + text), `aria-live` for polling results, keyboard navigation, `prefers-reduced-motion`.

### E2. Shared shell and a landing page (P0)
- One header on every page: logo, nav (Worker, Reviewer, Verify, Operator), environment chips (Demo mode, Chain: Sepolia), theme toggle.
- **New `/` landing page:** one-sentence promise, a 5-step "how it works" strip (Collect, Validate, Review, Seal and anchor, Verify), three buttons (**Try as a worker**, **Open review console**, **Verify a sample card**), and a "What it proves / does not prove" box. A first-time judge should know where to click within 5 seconds.
- Footer: honesty line ("synthetic data, testnet only") and links to README and limitations.

### E3. Review console (`/review`) (P0, based on current screenshot)
- **Problem seen:** findings dump hundreds of event ids; long per-session tables push decisions far down; page is a very long scroll.
- **Do:**
  1. **Evidence chips collapse:** show first 6 ids and "+N more" that expands in place; each chip jumps to that event in the timeline.
  2. **Sticky decision panel** (right side on wide screens, bottom bar on narrow) with Approve, Reject, note box, always visible.
  3. **Case summary header:** status chip, automated score as a gauge, top 3 findings in one sentence each, then details below.
  4. **Tabs inside a case:** Findings, Timeline, Artifacts, LLM advice, History.
  5. **Timeline:** one horizontal band per session with a shared legend, hover tooltips, and a "show event table" toggle that paginates (50 rows).
  6. **Artifact excerpts:** collapsed by default, and for R5/R6 matches **highlight the shared 5-grams** between the two artifacts side by side.
  7. Queue list shows age, persona, status and the highest-severity finding at a glance; filters stay (Pending, Approved, Rejected, All) plus search by user.
  8. Empty-state: "No cases yet. Open the worker app and run the padded profile" with a button, plus **Load demo scenarios** when demo mode is on.

### E4. Worker app (`/app`) (P0)
- **Stepper** with six labelled steps, completed steps clickable, current step highlighted, progress saved in the URL.
- **Scenario cards** with icon, title, one-line description, expected outcome badge (kept honest: "Expected: verified"), and a "Load demo scenarios" button.
- **Consent screen:** sessions as selectable cards with duration, skills, event count; a plain-language consent statement; summary of what will and will not be shared; expiry selector.
- **Agent activity:** live feed with friendly lines ("Checking timing of session s_07", "Comparing two artifacts"), spinner, elapsed time, and a visible "deterministic fallback used" notice if no LLM.
- **Result screen:** big banner, score gauge, findings as plain sentences with chips, next-action button; amber state shows a live "waiting for reviewer" indicator that updates on decision.
- **Issue and share:** field toggles with live preview of exactly what the employer will see (hidden fields shown as masked blocks), audience and expiry, copyable link, QR, download card.
- **Resume claim check:** two-column layout, claimed versus verified, status chips with icon + text, quote on expand, privacy sentence always visible, sample resume buttons.

### E5. Verifier page (`/v/{id}`) (P0, the most important screen)
- Order: (1) **verdict banner** (large icon, "Verified: not edited, issued by Sentinel" or the failure reason), (2) **checks list** with six rows (issuer key, signature, expiry/revocation, disclosures, holder binding, on-chain) each with pass/fail/unavailable icon and one plain sentence, (3) **what was shared** (revealed fields, count of hidden fields as masked rows), (4) **What this proves / does not prove** two-column box, (5) technical details collapsed (hashes, tx link, contract address, issuer fingerprint).
- A **timer-free "verified in N seconds" indicator** is optional; do not add fake timing.
- Print-friendly style and a clear mobile layout (employers will open links on phones).
- Failure states designed with the same care: edited, expired, revoked, wrong audience, anchor unavailable.

### E6. Operator page (`/issue`) (P1)
- Wallet status card (connected account, network, balance, "is allowed issuer" yes/no), one primary button per action, transaction progress (pending, confirmed, failed) with explorer link, and clear messages for missing MetaMask, wrong network, insufficient funds.

### E7. Share card (P1)
- Redesign `card.js` output: Sentinel mark, verified badge, revealed fields, QR, short link, issued and expiry dates, and a footer line "Proves integrity and issuer, not skill". Check Devanagari rendering. Provide PNG download.

### E8. Cross-cutting UI quality (P1)
- Loading skeletons, error toasts with retry, no raw JSON anywhere, empty states with a next action, consistent date and number formatting (basis points shown as percentages with one decimal).
- Responsive down to 360 px width; tables scroll inside their own container.
- Remove placeholder-looking data in demos (for example "Rohan Placeholder"): use realistic invented names so cards look credible, still clearly synthetic.

---

## F. Suggested two-day order

**Day 1**
1. A1 live Sepolia anchors (1 to 2 h)
2. B6 start-up checks + `/api/health` (1 h)
3. E1 design tokens + E2 shell and landing (3 h)
4. E5 verifier redesign (2 h)
5. E3 review console quick wins: chip collapse, sticky decision, tabs (2 to 3 h)

**Day 2**
1. E4 worker app polish (2 h)
2. A2 metrics: live-LLM run + outsider timing trials (2 h)
3. A3 README Data/Limitations/Setup + C4 trust panel + B4 docs tidy (2 h)
4. A5 translation check or label (30 min)
5. A4 record the video, check links, fill Unstop (3 h)
6. B1/B2/B7 refactors only if everything above is done and tests are green

**Cut order if short:** C5 bonuses, C2 Ollama, B1/B2 refactors, E6/E7 polish, C3 mitigation (keep the honest reporting).
**Never cut:** A1, A2, A3, A4, E5 verifier, the "does not prove" panel, tests green.

---

## G. Definition of done for this update
- [ ] Live anchors exist and the verifier shows all three chain states
- [ ] Metrics table and outsider timing results committed
- [ ] README has Data, Limitations, Setup, results and a Rings paragraph
- [ ] Landing page, shared shell and design tokens in place on all pages
- [ ] Review console no longer shows long raw id lists; decision panel stays visible
- [ ] Verifier shows six checks, proves/does-not-prove box and designed failure states
- [ ] `/api/health` and start-up config validation work
- [ ] Tests, `ruff` and CI green; no secrets in the repo; demo video and links checked in a private window