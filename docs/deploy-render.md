# Deploy Sentinel on Render

Sentinel is **one service**: FastAPI serves the API and all web pages (`/app`,
`/review`, `/issue`, `/v/{id}`). There is no separate frontend to deploy and no
external database — the SQLite file and the three signing keys live on a Render
**persistent disk**.

## Prerequisites

- A GitHub (or GitLab) repo containing this project.
- A Render account and a **paid instance** (Starter or higher): persistent disks
  are not available on the free plan, and without a disk the keys and database
  are wiped on every deploy.
- Optional: a Gemini API key (without it the app uses the deterministic
  fallback and everything still works) and Sepolia RPC + registry address
  (without them anchoring/on-chain checks are disabled).

## 1. Push the repo

Make sure `.env`, `keys/` and `data/` are **not** committed — `.gitignore`
already excludes them. `render.yaml` and `scripts/render-start.sh` are the only
new files needed.

```bash
git add render.yaml scripts/render-start.sh docs/deploy-render.md sentinel/app.py tests/test_health.py README.md
git commit -m "chore(deploy): add Render blueprint and start script"
git push
```

## 2. Create the Blueprint on Render

1. Render Dashboard → **New** → **Blueprint**.
2. Pick the repo. Render reads `render.yaml` and proposes a web service named
   `sentinel` with a 1 GB disk mounted at `/var/data`.
3. Fill in the optional secrets when prompted (leave blank to skip):
   - `GEMINI_API_KEY`
   - `SEPOLIA_RPC_URL`
   - `REGISTRY_ADDRESS` — for the Sepolia registry, see
     [`docs/anchors.md`](anchors.md); or deploy your own with
     `cd contracts && npx hardhat run scripts/deploy.ts --network sepolia`.
4. Apply / Deploy. Render builds with `pip install .` and starts with:

   ```bash
   bash scripts/render-start.sh
   ```

## 3. What happens on first boot

`scripts/render-start.sh`:

1. Points `SENTINEL_DB` and `SENTINEL_KEYS_DIR` at `/var/data` (from
   `render.yaml`).
2. Creates the directories if missing.
3. Runs `python -m sentinel.keys init` — creates `issuer`, `rings_sim` and
   `holder` keys on the disk the first time, and **keeps** them on every later
   boot/deploy.
4. Starts a single Uvicorn process on `$PORT` with proxy headers enabled.

Render's health check is `GET /healthz`, a fast liveness endpoint that never
touches the DB, keys or RPC.

## 4. Verify the deployment

```bash
# Fast liveness (what Render checks)
curl -s https://<your-service>.onrender.com/healthz

# Full diagnostics: DB, keys, LLM mode, RPC reachability, config warnings
curl -s https://<your-service>.onrender.com/api/health | python3 -m json.tool
```

Expected: `/healthz` returns `{"status":"ok"}`. `/api/health` returns
`"status": "ok"`, or `"degraded"` only if you configured Sepolia but the RPC is
unreachable (warnings about unset Gemini/Sepolia are normal and do not break
anything).

Seed the demo data (needs `SENTINEL_DEMO_MODE=true`, which is set in
`render.yaml`):

```bash
curl -X POST https://<your-service>.onrender.com/api/demo/seed
```

Then open in a browser:

| Page | URL |
|---|---|
| Worker | `https://<your-service>.onrender.com/app` |
| Review console | `https://<your-service>.onrender.com/review` |
| Operator | `https://<your-service>.onrender.com/issue` |
| Verifier | open a share link (`/v/{presentation_id}`) from the worker page |

Render serves HTTPS automatically, so the browser verifier (WebCrypto) works.

## 5. Redeploys and updates

Push to the branch Render tracks; it rebuilds and restarts automatically.
The disk keeps the database and keys, so existing records and share links keep
verifying. Do **not** delete or replace the disk unless you intend to reset all
records.

## 6. Backups

From the Render **Shell** tab (or via a job):

```bash
cp /var/data/sentinel.db /var/data/backups/sentinel-$(date +%F).db
ls -la /var/data/keys          # issuer_p256.pem, rings_sim_p256.pem, holder_p256.pem
```

Keep a copy of `/var/data/keys` off-platform: losing the issuer/holder keys
invalidates every previously issued record and presentation.

## 7. Security notes

- `/review` and `/issue` have **no authentication** (the prototype hard-codes a
  demo reviewer and uses MetaMask on `/issue`). Keep data synthetic, and if the
  URL is public restrict those paths (e.g. a proxy or a private network), or
  set `SENTINEL_DEMO_MODE=false` to disable seeding.
- Sepolia is a testnet demo of the mechanism; use only a throwaway wallet.
- Never put `DEPLOYER_PRIVATE_KEY` on the Render service — it is only needed
  locally when running the Hardhat deploy script. MetaMask signs on `/issue`.
- If you want a lock-down checklist before sharing the URL: set
  `SENTINEL_DEMO_MODE=false` in the Render dashboard and restart.

## Troubleshooting

- **Health check failing**: open the Render logs. The app prints a config
  report on boot (`[sentinel config] ERROR/WARN ...`) without leaking secrets.
- **`keys_unavailable` (503)**: keys missing from `/var/data/keys`. Check the
  disk is mounted at `/var/data` and `SENTINEL_KEYS_DIR` points there, then
  restart (the start script recreates missing keys).
- **Records verified locally fail on Render**: a fresh Render deployment generates
  its own keys. Either re-seed on Render, or copy your local `keys/` and
  `sentinel.db` to `/var/data` before first use.
- **Verifier fails only in the browser**: the page must be opened over HTTPS
  (Render provides it) and it loads `ethers` from jsDelivr, so the visitor's
  browser needs internet access to that CDN.
