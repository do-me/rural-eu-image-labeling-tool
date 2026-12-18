# Rural EU Image Labeling Tool

Minimal, bare-metal web application for blind human annotation of rural European ground-level photography.

## Screenshots

### Labeling workspace (light mode)
Full-width two-pane studio with Stage 0 usability and camera viewpoint gates, 5 numbered taxonomy axes (`Land`, `Built`, `Activity`, `Condition`, `Organisms`, plus `All 5`), always-visible inline reference examples (toggleable), required subtype controls, and live dominant/certainty chips.

![Labeling workspace in light mode](docs/screenshots/02-labeling-workspace.png)

### Returning-user prompt (zero overwrites)
Entry asks only for a labeler name. Returning raters are prompted to resume at their first unlabeled photo or open a fresh attempt (`attempt_no + 1`) while previous labels stay archived and untouched.

![Returning-user prompt](docs/screenshots/01-return-prompt.png)

### Interactive zoom lightbox (dark mode)
Click the main photo or **Zoom** to inspect details from `100%` to `500%` using the mouse wheel, trackpad, `+` / `-` / `0` keys, or click-drag panning. Light and dark modes follow OS preference by default and can be toggled manually.

![Interactive zoom lightbox in dark mode](docs/screenshots/03-zoom-dark-mode.png)

### Live admin dashboard (`/admin`)
Protected by `LABELER_ADMIN_TOKEN`. Queries SQLite live for KPI metrics, per-rater progress, Stage 0 breakdown, top Layer 1 features, daily activity, campaign uploads (multi-file or `.zip`), and 1-click exports (**JSON**, **Apache Parquet**, **NDJSON audit log**, and **hot SQLite snapshot**).

![Live admin dashboard](docs/screenshots/04-admin-dashboard.png)

## Durability and architecture

- **Hidden server-side priority queue & simplified rater UX:** Labelers simply enter their name and how many images they want to label (default `50`, with quick presets `25 / 50 / 100 / 200 / All`), with zero sampling/batch/IRR jargon exposed. Administrators set per-image priority weights via `POST /api/admin/campaigns/{campaign_id}/priorities` (matching `image_id`, `blind_id`, or `original_filename`), and serialized SQLite `BEGIN IMMEDIATE` allocations pull highest-priority untouched/IRR images first while preventing overlap between concurrent raters.
- **Human-ergonomics hardened (`Taxonomy v3.2.4-freeze-candidate` default):** Bundles `app/defaults/taxonomy_v3_2_4.json` (`62` Layer-1 classes + `QA00` safety valve, `8` required subtype parents, `91` subtypes, Stage-0 `historic_or_archival_photo` flag, optional viewpoint on `PG_OUTDOOR_CLOSEUP`), `269` visually verified open-licensed European exemplar photos (`3` per parent + `1` per substantive subtype, all zoomable), and a `20`-image read-only **Tutorial Mode** (`/api/tutorial`). Organizes the right-hand workspace into a clean left-to-right flow (**Tab 0: Scene & View**, **Tabs 1–5: Feature Axes**, **All 5**, and **Summary** with Dominant Feature radios + scene flags + `QA00`), with draggable vertical panel splitters, full untruncated `Include`/`Exclude` bullet cards, hoverable/clickable class cross-references, progressive subtype expansion that keeps selected subtypes permanently visible as chips, unified `Certain` / `Likely` dropdowns, floating zero-CLS overlay toasts, and URL query-string state persistence across reloads.
- **Always-on auto-save + manual confirm:** Every labeler action automatically fires a coalesced single-flight draft save to SQLite (or caches a local browser draft offline, plus `sendBeacon` on tab close). Explicit **Confirm** and **Confirm & Next** (`Ctrl/Cmd+Enter`) validate all `v3.2.4` rules and finalize completion.
- **Single-file SQLite WAL:** Runs in one Python process (`workers=1`) with `PRAGMA journal_mode=WAL`, `PRAGMA synchronous=FULL`, `PRAGMA busy_timeout=30000`, `PRAGMA foreign_keys=ON`, and serialized `BEGIN IMMEDIATE` write transactions.
- **Layered zero-data-loss protection:** Every save appends to an immutable `annotation_events` table, mirrors synchronously to an `os.fsync()`-flushed NDJSON journal (`data/journal/annotation_events.ndjson` with short-write truncation safety), enforces client-side idempotency keys (`client_request_id`), caches offline drafts in `localStorage` keyed by server revision, and writes automatic rolling hot backups via `sqlite3.Connection.backup()` (`data/backups/`).
- **Minimal dependencies and strict security:** FastAPI + SQLite + vanilla ES modules (no database daemon, no JS bundler, no external CDN). Strict CSP (`default-src 'self'`, zero `'unsafe-inline'`), signed `HttpOnly` `SameSite=Strict` admin cookie, constant-time token comparison, fail-closed `Origin`/`Sec-Fetch-Site` CSRF checks (with trusted `X-Forwarded-Host` support), and per-IP failed-login rate limiting.
- **Automatic `.env` loading:** Both `python -m app.main` and `scripts/seed_eu27_campaign.py` load `.env` from the repository root automatically without overriding already-set process environment variables.

---

## First-time setup: initial 2,000-image EU-27 campaign

Follow these exact steps to deploy the initial stratified 2,000-image EU-27 blind benchmark (`eu27-rural-v311`) on a bare-metal Linux server (Ubuntu/Debian).

### 1. Create the service user and install dependencies

```bash
# Install uv if not already installed
curl -LsSf https://astral.sh/uv/install.sh | sh

# Create dedicated unprivileged service user
sudo useradd --system --no-create-home --shell /usr/sbin/nologin labeler

# Clone into /opt and install pinned dependencies from uv.lock
sudo mkdir -p /opt/rural-eu-image-labeling-tool
sudo chown "$USER:$USER" /opt/rural-eu-image-labeling-tool
git clone git@github.com:do-me/rural-eu-image-labeling-tool.git /opt/rural-eu-image-labeling-tool
cd /opt/rural-eu-image-labeling-tool
uv sync --frozen

# Create writable runtime data directory (required before starting systemd with ProtectSystem=strict)
mkdir -p data
```

### 2. Configure `.env`

```bash
cp .env.example .env
# Generate a strong admin token and separate cookie signing secret:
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

Protect `.env` permissions and set directory ownership:

```bash
chmod 600 .env
sudo chown -R labeler:labeler /opt/rural-eu-image-labeling-tool
```

### 3. Transfer the blind 2,000-image package (exclude the private crosswalk)

> **Important:** `benchmark_annotation_pkg/PRIVATE_key_crosswalk.csv` maps `RS_0001..RS_2000` back to source platform, coordinates, country, and metadata. **Never copy `PRIVATE_key_crosswalk.csv` onto the labeling server** so annotation remains strictly blind.

Run this from your workstation to transfer only the blind assets (`images_blind/`, `blind_annotation_manifest.json`, `taxonomy_v3_1.json`, and `labeling_ui/exemplars/` — ~148 MB total):

```bash
rsync -avz --progress \
  --exclude 'PRIVATE_key_crosswalk.csv' \
  /path/to/benchmark_annotation_pkg/ \
  user@your-server:/tmp/benchmark_annotation_pkg/
```

### 4. Seed the 2,000-image campaign into SQLite

On the server, run the seeder as the `labeler` user so all created files (`data/annotations.sqlite`, `data/campaigns/eu27-rural-v311/`, `data/exemplars/`) have the right ownership:

```bash
sudo -u labeler /opt/rural-eu-image-labeling-tool/.venv/bin/python \
  /opt/rural-eu-image-labeling-tool/scripts/seed_eu27_campaign.py \
  --pkg-dir /tmp/benchmark_annotation_pkg \
  --campaign-id eu27-rural-v311 \
  --campaign-name "EU-27 Rural Benchmark v3.1.1" \
  --description "Stratified 2,000-image EU-27 blind rural benchmark"
```

Expected output:

```text
Seeded campaign 'eu27-rural-v311' with 2,000 images into /opt/rural-eu-image-labeling-tool/data
```

Verify `171` exemplar thumbnails + `manifest.json` are in `data/exemplars/`, then remove the temporary staging copy:

```bash
ls /opt/rural-eu-image-labeling-tool/data/exemplars/manifest.json
rm -rf /tmp/benchmark_annotation_pkg
```

### 5. Enable `systemd` and put Caddy or Nginx in front for TLS

```bash
sudo cp /opt/rural-eu-image-labeling-tool/deploy/rural-labeler.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now rural-labeler.service
sudo systemctl status rural-labeler.service --no-pager
```

*(If you set `LABELER_DATA_DIR` to a path other than `/opt/rural-eu-image-labeling-tool/data`, update `ReadWritePaths=` in `/etc/systemd/system/rural-labeler.service` to match.)*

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

### 6. Verify live health and off-host backups

```bash
# Confirm server health and campaign count
curl -fsS http://127.0.0.1:8765/api/health
# -> {"status":"ok","campaigns":1}
```

Open `https://labels.example.org/` to verify images and inline reference examples load, and open `https://labels.example.org/admin` to sign in with `LABELER_ADMIN_TOKEN`.

For off-host disaster recovery, schedule an hourly/daily sync of `data/backups/` and `data/journal/annotation_events.ndjson` (never copy the live `-wal` file directly; use `data/backups/` or `GET /api/admin/backup/sqlite`):

```bash
# Example daily cron pull from a backup host:
rsync -az user@your-server:/opt/rural-eu-image-labeling-tool/data/backups/ ~/rural_labeler_backups/
rsync -az user@your-server:/opt/rural-eu-image-labeling-tool/data/journal/ ~/rural_labeler_backups/journal/
```

---

## Local development quick start

```bash
cp .env.example .env
uv run python -m app.main
```

- Labeler UI: `http://127.0.0.1:8765/`
- Admin dashboard: `http://127.0.0.1:8765/admin` (if `LABELER_ADMIN_TOKEN` is unset, an initial token is auto-generated at `data/.admin_token` with `chmod 600`)

### Adding more campaigns later

Sign in to `/admin` and use **Upload new campaign** to drag-and-drop multiple `.jpg`/`.png`/`.webp` files or a `.zip` archive (optionally with a custom taxonomy JSON). Existing campaigns and labels are never modified.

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
