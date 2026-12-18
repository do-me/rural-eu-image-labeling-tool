# Rural EU Image Labeling Tool

Minimal, bare-metal web application for blind human annotation of rural European ground-level photography using the GRANULAR v3.2.4 visual taxonomy.

## Live interactive preview (GitHub Pages)

Try the full interface directly in your browser without installing anything:

**[Open the interactive preview](https://do-me.github.io/rural-eu-image-labeling-tool/)**

- **10 open-licensed rural European sample images** across 6 platforms (Panoramio, Panoramax, Flickr, Wikimedia Commons, Eurostat LUCAS, GBIF/iNaturalist) to label from scratch.
- **All card, Stage-0, and subtype reference examples** (`237` curated exemplar photos across `305` reference slots), zoomable with license attribution.
- **20-image read-only Tutorial Mode** showing pre-labeled gold examples with concise coding rationales.
- **Full workflow simulated locally in `localStorage`**: returning-user resume vs. fresh attempt, auto-save, dynamic batch settings, dark/light mode, URL state persistence, and a live **[Admin dashboard preview](https://do-me.github.io/rural-eu-image-labeling-tool/admin.html)** with client-side JSON and NDJSON export.
- **Zero code duplication**: `.github/workflows/deploy-pages.yml` builds the static preview directly from `app/static/` and `app/defaults/` via [`scripts/build_demo_site.py`](scripts/build_demo_site.py) on every push to `main`, so the preview never drifts from the production app.

## Screenshots

### Two-column Scene & View (Stage 0) and full-bleed exemplar cards
Left-to-right workflow with Stage 0A (Frame usability) and Stage 0B (Camera viewpoint) side-by-side, configurable card density (`1` to `10` cards per row) and reference count (`0` to `3` example images per card), draggable vertical splitters, and inline zoom/pan on the target photo.

![Scene and View workspace](docs/screenshots/01-stage0-workspace.png)

### Layer-1 taxonomy cards, hover exclusions, and spotlight subtype drawer
Full-bleed card imagery, positive-only card summaries with foreground hover drawers for exclusion rules, hoverable/clickable class cross-references, and a spotlight subtype picker that dims inactive cards while keeping selected subtypes permanently visible as chips.

![Layer-1 feature cards and subtype drawer](docs/screenshots/02-layer1-workspace.png)

### Live admin dashboard (`/admin`)
Protected by `LABELER_ADMIN_TOKEN` when self-hosted (pre-populated in the static browser preview). Queries SQLite live for KPI metrics, per-rater progress, Stage 0 breakdown, top Layer 1 features, daily activity, campaign uploads (multi-file or `.zip`), and 1-click exports (**JSON**, **Apache Parquet**, **NDJSON audit log**, and **hot SQLite snapshot**).

![Live admin dashboard](docs/screenshots/03-admin-dashboard.png)

## Durability and architecture

- **Hidden server-side priority queue and simplified rater UX:** Labelers enter their name and how many images they want to label (default `50`, with quick presets `25 / 50 / 100 / 200 / All`), with zero sampling or IRR jargon exposed. Administrators set per-image priority weights via `POST /api/admin/campaigns/{campaign_id}/priorities`, and serialized SQLite `BEGIN IMMEDIATE` allocations pull highest-priority untouched/IRR images first while preventing overlap between concurrent raters.
- **Human-ergonomics hardened (`Taxonomy v3.2.4` default):** Bundles [`app/defaults/taxonomy_v3_2_4.json`](app/defaults/taxonomy_v3_2_4.json) (`62` Layer-1 classes + `QA00` safety valve, `8` required subtype parents, `91` subtypes, Stage-0 `historic_or_archival_photo` flag, optional viewpoint on `PG_OUTDOOR_CLOSEUP`), `237` visually verified open-licensed European exemplar photos across Stage 0, Layer 1, and subtypes, and a `20`-image read-only **Tutorial Mode** (`/api/tutorial`). Organizes the workspace into **Tab 0: Scene & View**, **Tabs 1–5: Feature Axes**, **All**, and **Summary** with Dominant Feature radios, scene flags, and `QA00`, plus URL query-string state persistence across reloads.
- **Always-on auto-save and manual confirm:** Every labeler action fires a coalesced single-flight draft save to SQLite (with local offline draft caching and `sendBeacon` on tab close). Explicit **Confirm** and **Confirm & Next** (`Ctrl/Cmd+Enter`) validate all `v3.2.4` rules and finalize completion.
- **Single-file SQLite WAL:** Runs in one Python process (`workers=1`) with `PRAGMA journal_mode=WAL`, `PRAGMA synchronous=FULL`, `PRAGMA busy_timeout=30000`, `PRAGMA foreign_keys=ON`, and serialized `BEGIN IMMEDIATE` write transactions.
- **Layered zero-data-loss protection:** Every save appends to an immutable `annotation_events` table, mirrors synchronously to an `os.fsync()`-flushed NDJSON journal (`data/journal/annotation_events.ndjson`), enforces client-side idempotency keys (`client_request_id`), caches offline drafts in `localStorage` keyed by server revision, and writes automatic rolling hot backups via `sqlite3.Connection.backup()` (`data/backups/`).
- **Minimal dependencies and strict security:** FastAPI + SQLite + vanilla ES modules (no database daemon, no JS bundler, no external CDN). Strict CSP (`default-src 'self'`, zero `'unsafe-inline'`), signed `HttpOnly` `SameSite=Strict` admin cookie, constant-time token comparison, fail-closed `Origin`/`Sec-Fetch-Site` CSRF checks (with trusted `X-Forwarded-Host` support), and per-IP failed-login rate limiting.
- **Automatic `.env` loading:** Both `python -m app.main` and `scripts/seed_eu27_campaign.py` load `.env` from the repository root automatically without overriding already-set process environment variables.

---

## Local development quick start

```bash
cp .env.example .env
uv run python -m app.main
```

- Labeler UI: `http://127.0.0.1:8765/`
- Admin dashboard: `http://127.0.0.1:8765/admin` (if `LABELER_ADMIN_TOKEN` is unset, an initial token is auto-generated at `data/.admin_token` with `chmod 600`)

### Building the static preview locally

```bash
python3 scripts/build_demo_site.py --out-dir _site
python3 -m http.server 8766 --directory _site
```

Open `http://127.0.0.1:8766/` to test the exact same static bundle that GitHub Actions deploys to GitHub Pages.

### Adding campaigns

Sign in to `/admin` and use **Upload new campaign** to drag-and-drop multiple `.jpg`/`.png`/`.webp` files or a `.zip` archive (optionally with a custom taxonomy JSON). Existing campaigns and labels are never modified.

---

## Production bare-metal deployment

Follow these steps to deploy a blind annotation campaign (for example, the 2,000-image EU-27 benchmark `eu27-rural-v324`) on Ubuntu/Debian.

### 1. Create the service user and install dependencies

```bash
curl -LsSf https://astral.sh/uv/install.sh | sh
sudo useradd --system --no-create-home --shell /usr/sbin/nologin labeler

sudo mkdir -p /opt/rural-eu-image-labeling-tool
sudo chown "$USER:$USER" /opt/rural-eu-image-labeling-tool
git clone https://github.com/do-me/rural-eu-image-labeling-tool.git /opt/rural-eu-image-labeling-tool
cd /opt/rural-eu-image-labeling-tool
uv sync --frozen
mkdir -p data
```

### 2. Configure `.env`

```bash
cp .env.example .env
python3 -c "import secrets; print('LABELER_ADMIN_TOKEN=' + secrets.token_urlsafe(32)); print('LABELER_SESSION_SECRET=' + secrets.token_urlsafe(32))"
```

Edit `.env` for HTTPS behind a local reverse proxy (Caddy or Nginx):

```env
LABELER_HOST=127.0.0.1
LABELER_PORT=8765
LABELER_DATA_DIR=/opt/rural-eu-image-labeling-tool/data
LABELER_ADMIN_TOKEN=<paste-generated-admin-token>
LABELER_SESSION_SECRET=<paste-generated-session-secret>
LABELER_SECURE_COOKIES=1
LABELER_TRUSTED_PROXIES=127.0.0.1,::1
LABELER_BACKUP_EVERY_N_SAVES=25
LABELER_MAX_BACKUPS=20
```

Protect `.env` permissions and set ownership:

```bash
chmod 600 .env
sudo chown -R labeler:labeler /opt/rural-eu-image-labeling-tool
```

### 3. Transfer the blind image package (exclude any private crosswalk)

> **Important:** Never copy private crosswalk files mapping blind IDs back to coordinates, country, or uploader metadata onto the labeling server so annotation stays strictly blind.

```bash
rsync -avz --progress \
  --exclude 'PRIVATE_key_crosswalk.csv' \
  /path/to/benchmark_annotation_pkg/ \
  user@your-server:/tmp/benchmark_annotation_pkg/
```

### 4. Seed the campaign into SQLite

```bash
sudo -u labeler /opt/rural-eu-image-labeling-tool/.venv/bin/python \
  /opt/rural-eu-image-labeling-tool/scripts/seed_eu27_campaign.py \
  --pkg-dir /tmp/benchmark_annotation_pkg \
  --campaign-id eu27-rural-v324 \
  --campaign-name "EU-27 Rural Benchmark v3.2.4" \
  --description "Stratified 2,000-image EU-27 blind rural benchmark"
rm -rf /tmp/benchmark_annotation_pkg
```

### 5. Enable `systemd` and put Caddy or Nginx in front for TLS

```bash
sudo cp /opt/rural-eu-image-labeling-tool/deploy/rural-labeler.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now rural-labeler.service
sudo systemctl status rural-labeler.service --no-pager
```

**Caddyfile (recommended, automatic Let's Encrypt TLS):**

```caddy
labels.example.org {
    reverse_proxy 127.0.0.1:8765 {
        header_up Host {host}
        header_up X-Forwarded-Host {host}
        header_up X-Forwarded-Proto {scheme}
    }
}
```

**Nginx server block (alternative):**

```nginx
server {
    listen 443 ssl http2;
    server_name labels.example.org;

    client_max_body_size 1100M;

    location / {
        proxy_pass http://127.0.0.1:8765;
        proxy_set_header Host $http_host;
        proxy_set_header X-Forwarded-Host $http_host;
        proxy_set_header X-Forwarded-Proto $scheme;
        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
    }
}
```

### 6. Verify health and off-host backups

```bash
curl -fsS http://127.0.0.1:8765/api/health
```

For off-host disaster recovery, schedule an hourly or daily sync of `data/backups/` and `data/journal/annotation_events.ndjson` (never copy the live `-wal` file directly; use `data/backups/` or `GET /api/admin/backup/sqlite`):

```bash
rsync -az user@your-server:/opt/rural-eu-image-labeling-tool/data/backups/ ~/rural_labeler_backups/
rsync -az user@your-server:/opt/rural-eu-image-labeling-tool/data/journal/ ~/rural_labeler_backups/journal/
```

## Docker

```bash
cp .env.example .env
# Set LABELER_ADMIN_TOKEN in .env
docker compose up -d --build
```

## Running tests

```bash
uv run --group dev pytest -v
```
