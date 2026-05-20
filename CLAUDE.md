# Tamil Nadu Election Analyser — `tnelection2026`

Two products under one repo:

- **Live scoreboard** (Bun + cron, *existing*) — `scrape.ts` pulls ECI's TN Assembly results every 2 minutes during counting, `insights.ts` rolls them up, `update.sh` commits `results.csv` + `docs/insights.json` to GitHub for the static dashboard.
- **Analyser pipeline** (Python + DuckDB + Hetzner S3, *new*) — ingests booth-level results, voter rolls, candidate affidavits, historical results, and caste/religion estimates into `s3://tnelection2026/`, then derives insights with DuckDB.

The two share no code. Bun keeps doing what it already does; Python is additive.

---

## Execution rule — `deemwar-app1` default, **laptop** for TN-government-hosted sources

Most spikes run on `ssh deemwar-app1` (Hetzner, 78.46.65.254 / wg 10.8.0.2, alias `deemwar-app1`). **Exception:** `elections.tn.gov.in` (the TN State CEO portal) and `chennaicorporation.gov.in` **geo-block foreign IPs** — TCP connection from the German Hetzner box times out. So:

| Spike | Where it runs | Reason |
|---|---|---|
| `results` | deemwar-app1 | ECI subdomains reachable from Germany |
| `form20` | **laptop** (Indian IP) | TN CEO geo-blocks foreign IPs |
| `voters` | **laptop** (Indian IP) | Same TN CEO geo-block |
| `candidates` | deemwar-app1 | MyNeta reachable from Germany |
| `historical` | deemwar-app1 | ECI archive + TCPD reachable |
| `caste` | deemwar-app1 | Wikipedia + news + (uses `voters` parquet read from S3) |
| `religion` | deemwar-app1 | Census + (uses `voters` parquet read from S3) |
| `alliance` | deemwar-app1 | Wikipedia reachable |
| `geo` | deemwar-app1 | DataMeet on GitHub reachable |

Both hosts read the same env file shape (same Hetzner S3 creds) and write to the same `s3://tnelection2026/` bucket. Spikes are pure functions of network → S3 — they don't care which host ran them.

Laptop env: `/Users/muthuishere/muthu/gitworkspace/vote/infra/vault/production/.env.production` (gitignored, source via `set -a; . infra/vault/production/.env.production; set +a`).

Server env: `/root/.config/tnelection2026/env` (mode 600).

Layout on the server (root user):

| Path | Purpose |
|---|---|
| `/root/tnelection2026/` | Code (rsynced from laptop, `pipelines/`, `pyproject.toml`, `uv.lock`, `.venv/`) |
| `/root/.config/tnelection2026/env` | Hetzner S3 creds, mode 600. Holds `S3_*` and `AWS_*` only — no Cloudflare or unrelated secrets. |

Run a server-side spike:

```bash
ssh deemwar-app1
cd /root/tnelection2026
export PATH="$HOME/.local/bin:$PATH"        # uv lives here
set -a; . /root/.config/tnelection2026/env; set +a
uv run python pipelines/<spike>.py --ac 13  # Kolathur pilot
```

Run a laptop-side spike (form20, voters):

```bash
cd /Users/muthuishere/muthu/gitworkspace/vote
set -a; . infra/vault/production/.env.production; set +a
uv run python pipelines/form20.py --ac 13
```

Local development:

```bash
# from /Users/muthuishere/muthu/gitworkspace/vote/
rsync -a --delete --exclude='.git' --exclude='node_modules' --exclude='infra' \
  --exclude='.claude' --exclude='*.csv' --exclude='docs' \
  pipelines/ pyproject.toml deemwar-app1:/root/tnelection2026/
```

---

## Storage — Hetzner Object Storage, `s3://tnelection2026/`

- **Endpoint:** `hel1.your-objectstorage.com` (region `hel1`)
- **Bucket:** `tnelection2026` — **private**, no public ACL grants
- **Auth:** same Hetzner project credentials as the existing `stockresearch` bucket (single access key for now; split per-bucket later if blast radius becomes a concern)
- **Client:** `boto3` from inside Python. No `awscli`, no `s3cmd`. (Hetzner gotcha: do **not** call `put_public_access_block` — it succeeds, then locks the access key itself out of `PutObject`. `bootstrap_bucket.py` deliberately avoids that call.)

### Layout — one folder per dataset, raw + curated underneath

```
s3://tnelection2026/
├── results/    {raw,curated}/year=YYYY/ac=NN/...              # ECI live results, round × candidate
├── form20/     {raw,curated}/year=YYYY/ac=NN/booth=NNN/...    # Booth-level final votes (PDF)
├── voters/     {raw,curated}/year=YYYY/ac=NN/booth=NNN/...    # Electoral rolls (TN CEO PDFs)
├── candidates/ {raw,curated}/year=YYYY/ac=NN/...              # Affidavits, education, assets, criminal cases
├── historical/ {raw,curated}/year=YYYY/ac=NN/...              # 2011, 2016, 2021 Assembly + 2024 LS, re-aligned to current ACs
├── caste/      {raw,curated}/year=YYYY/ac=NN/...              # Caste estimates (AC + booth-inferred)
├── religion/   {raw,curated}/year=YYYY/ac=NN/...              # Religion estimates (AC + booth-inferred)
├── alliance/   {raw,curated}/year=YYYY/...                    # Party→alliance mapping per year
└── geo/        {raw,curated}/...                              # AC polygons + booth GPS points
```

- `raw/` — original HTML / PDF / JSON exactly as fetched. Never mutated. Audit trail; re-derivable.
- `curated/` — typed Parquet, partitioned by `year` / `ac` (and `booth` where relevant). Read by DuckDB for insights.

---

## Phase order

1. **Phase 1 — Raw dump.** Spike fetches a source and uploads bytes to `s3://tnelection2026/<dataset>/raw/...`.
2. **Phase 2 — Curated parquet.** Spike's `curate()` reads from `raw/`, normalises, writes `s3://tnelection2026/<dataset>/curated/...parquet` via DuckDB `COPY ... TO 's3://...' (FORMAT PARQUET)`.
3. **Phase 3 — Insights.** DuckDB queries across datasets → `docs/insights/<ac>.json` (consumed by the existing static dashboard).

Build datasets up only as far as the analysis needs them. Phase 1 across all spikes for Kolathur first, then Phase 2 for everything, then Phase 3.

---

## Pilot scope — Kolathur (AC 13, Chennai)

Every spike runs end-to-end on AC 12 before any other AC. Same code path, parameter only — `--ac 12` vs `--ac all`. Switch to all-TN only after Kolathur exercises every dataset cleanly.

Approx grain at pilot scale:

| Dataset | Rows for Kolathur |
|---|---|
| `results` | ~200 (round × candidate) |
| `form20` | ~3,000 (booth × candidate) |
| `voters` | ~300,000 (one row per voter, booth-tagged) |
| `candidates` | ~15 |
| `historical` | ~50 (across 4 elections) |
| `caste` / `religion` (AC-level) | ~5 each |
| `caste` / `religion` (booth-inferred) | ~300 each |

---

## Analytical goal — booth-level voting-by-caste/religion

The pipeline's purpose: **"given a booth's caste/religion composition, how did it vote?"** All scope follows from that.

```
form20 (booth × candidate votes)              ──┐
                                                ├─► booth-level vote-by-community analysis
voters (booth voter rolls, CAPTCHA-gated)       │
   → _name_inference (surname → religion + caste)
   → booth_composition (booth × religion/caste %) ┘
```

`candidates/` (assets/criminal/education per candidate) is **deprioritized** — useful for follow-up "candidate quality vs swing" cuts, but not the primary frame.

## Spikes — `pipelines/<name>.py`

| Spike | Source | Grain | Priority |
|---|---|---|---|
| `bootstrap_bucket.py` | — | one-shot bucket + folder skeleton | one-time |
| `results.py` | `results.eci.gov.in` Constituencywise + Roundwise | AC × candidate + round × candidate | high (done) |
| `form20.py` | TN CEO Form 20 PDFs | **booth × candidate** | **critical path** |
| `voters.py` | TN CEO electoral roll PDFs (CAPTCHA) | **voter (booth-tagged)** | **critical path** — needs `2CAPTCHA_API_KEY` |
| `_name_inference.py` | (module, no I/O) | name → religion + caste + confidence | helper for voters/caste/religion |
| `caste.py` | ECI reservation flag + Wikipedia prose + (later) booth-inferred from voters | AC + (eventually) booth-inferred | high |
| `religion.py` | Census 2011 state baseline + (later) booth-inferred from voters | AC + (eventually) booth-inferred | high |
| `historical.py` | Wikipedia per-year TN election pages | per-AC final | medium |
| `alliance.py` | Wikipedia + seed | year × party | medium |
| `geo.py` | DataMeet `India_AC.shp` | AC polygon (booth GPS not public) | low |
| `candidates.py` | MyNeta | per candidate (assets/criminal/education) | **deprioritized** |

Every row in `caste`, `religion`, and `voters` carries `source_url` + `confidence` + `fetched_at`. Unverified estimates are accepted (user explicit) — no rows are excluded for low confidence — but attribution is non-negotiable.

### CAPTCHA strategy

TN CEO requires CAPTCHA per booth-roll PDF. Resolved via [2captcha](https://2captcha.com/) paid service. Mint a key, export as `2CAPTCHA_API_KEY` on the laptop, then `pipelines/voters.py --probe` once (captures form fields) then `--ac 13` to run. Cost: ~$0.25 for Kolathur (238 booths), ~$50 for all-TN.

### Name inference

`_name_inference.py` is a rule-based Tamil-aware classifier. Religion: surname patterns for Muslim/Christian/Sikh/Jain; default Hindu. Caste: Tamil suffixes for Iyer, Iyengar, Mudaliar, Pillai, Naidu, Chettiar, Vanniyar (Gounder/Naicker), Thevar, Yadava (Konar), Nadar, Reddy. Heuristic — explicit `*_confidence` on every output. Works much better on full voter names than initial-style politician names (`VIJAYAKUMAR S` has no caste/religion signal).

---

## Stack on the analyser side

- **Python 3.11** (managed by `uv`)
- **`boto3`** — S3 client (Hetzner-compatible)
- **`duckdb`** — Parquet write, S3 read via httpfs, ad-hoc SQL
- **`polars`** — when DuckDB isn't enough
- **`httpx`** + **`selectolax`** — HTTP + HTML parsing
- **`pdfplumber`** — digital Form 20 / voter-roll PDFs (fall back to `tesseract` OCR if a district publishes scanned PDFs)

Install once on `deemwar-app1`:

```bash
curl -LsSf https://astral.sh/uv/install.sh | sh
# rsync code up, then:
cd /root/tnelection2026 && uv sync
```

---

## Bun stack notes (live scoreboard side only)

Below applies to `scrape.ts`, `insights.ts`, `update.sh` — the existing live scoreboard. The Python analyser pipeline does not use any of this.

Default to using Bun instead of Node.js.

- Use `bun <file>` instead of `node <file>` or `ts-node <file>`
- Use `bun test` instead of `jest` or `vitest`
- Use `bun build <file.html|file.ts|file.css>` instead of `webpack` or `esbuild`
- Use `bun install` instead of `npm install` or `yarn install` or `pnpm install`
- Use `bun run <script>` instead of `npm run <script>` or `yarn run <script>` or `pnpm run <script>`
- Bun automatically loads `.env`, so don't use dotenv.

### APIs

- `Bun.serve()` supports WebSockets, HTTPS, and routes. Don't use `express`.
- `bun:sqlite` for SQLite. Don't use `better-sqlite3`.
- `Bun.redis` for Redis. Don't use `ioredis`.
- `Bun.sql` for Postgres. Don't use `pg` or `postgres.js`.
- `WebSocket` is built-in. Don't use `ws`.
- Prefer `Bun.file` over `node:fs`'s readFile/writeFile.
- ``Bun.$`ls` `` instead of `execa`.

### Testing

Use `bun test` to run tests.

```ts#index.test.ts
import { test, expect } from "bun:test";

test("hello world", () => {
  expect(1).toBe(1);
});
```

### Frontend

Use HTML imports with `Bun.serve()`. Don't use `vite`. HTML imports fully support React, CSS, Tailwind. See `node_modules/bun-types/docs/**.md` for the API reference.
