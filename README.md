# Rural EU Image Labeling Tool

Minimal, bare-metal web application for blind human annotation of rural European ground-level photography using the GRANULAR v3.2.4 visual taxonomy.

## Live interactive preview (GitHub Pages)

Try the full interface directly in your browser without installing anything:

**[Open the interactive preview](https://do-me.github.io/rural-eu-image-labeling-tool/)**

- **10 open-licensed rural European sample images** across 6 platforms (Panoramio, Panoramax, Flickr, Wikimedia Commons, Eurostat LUCAS, GBIF/iNaturalist) to label from scratch.
- **All card, Stage-0, and subtype reference examples** (`237` curated exemplar photos across `305` reference slots), zoomable with license attribution.
- **20-image read-only Tutorial Mode** showing pre-labeled gold examples with concise coding rationales.
- **Full workflow simulated locally in `localStorage`**: returning-user resume vs. fresh attempt, auto-save, dynamic batch settings, dark/light mode, URL state persistence, and a live **[Admin dashboard preview](https://do-me.github.io/rural-eu-image-labeling-tool/admin.html)** with client-side JSON and NDJSON export.
- The preview shares the application UI and simulates its backend in one browser. The demo password is local, the admin screen accepts any value, and sample allocation follows a fixed order. Use a throwaway password. Anyone with access to that browser profile can inspect or clear demo data. Run a shared campaign on the Python server.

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

- **Allocation.** The server prioritizes universal anchors (capped per batch), open pairwise IRR overlaps, and untouched mini-wave images, then shuffles the selected batch using a deterministic per-rater slot hash decorrelated from selection hashes (`anchor_select` and `irr_select`) so anchors, 2nd-pass IRR items, and untouched items are uniformly distributed across batch positions. Early-wave IRR grabs are capped at one per peer (`peer_cap = 1`) while untouched singles remain abundant and relaxed automatically at tail end, guaranteeing full pairwise IRR clique coverage (`45/45` pairs across 10 raters) with zero stranded IRR and zero wasted non-IRR doubles. Administrators can adjust priorities or flags via `manifest.csv` at upload time or `POST /api/admin/campaigns/{campaign_id}/priorities` / `/flags`. The default is to return a smaller batch when no more eligible images exist. Stale leases can be reassigned, and selecting extra overlap at campaign creation permits sharing live work or repeating completed images.
- **Late work.** Previously assigned images can still be submitted from an open tab after release. Explicitly resuming an old attempt restores its released drafts. These cases may overlap with reassigned work. Admin exports carry `allocation_kind` and `released_at` for review. A never-assigned image is rejected.
- **Blind photographs.** Raters see random public identifiers. Uploads and seeds are decoded, oriented and saved as metadata-free PNGs. Budget for larger files. The admin export retains source filename, SHA-256, internal and public IDs. Older campaigns are normalized when served. Check image pixels, campaign descriptions and license text for identifying content before publication and retain source originals separately.
- **Human-ergonomics hardened (`Taxonomy v3.2.4` default):** Bundles [`app/defaults/taxonomy_v3_2_4.json`](app/defaults/taxonomy_v3_2_4.json) (`62` Layer-1 classes + `QA00` safety valve, `8` required subtype parents, `91` subtypes, Stage-0 `historic_or_archival_photo` flag, optional viewpoint on `PG_OUTDOOR_CLOSEUP`), `237` visually verified open-licensed European exemplar photos across Stage 0, Layer 1, and subtypes, and a `20`-image read-only **Tutorial Mode** (`/api/tutorial`). Organizes the workspace into **Tab 0: Scene & View**, **Tabs 1–5: Feature Axes**, **All**, and **Summary** with Dominant Feature radios, scene flags, and `QA00`, plus URL query-string state persistence across reloads.
- **Always-on auto-save and manual confirm:** The browser checkpoints edits locally and sends coalesced drafts to SQLite. Each confirmation waits in an ordered queue until a matching receipt arrives. Explicit **Confirm** and **Confirm & Next** (`Ctrl/Cmd+Enter`) validate all `v3.2.4` rules and finalize completion.
- **Single-file SQLite WAL:** Runs in one Python process (`workers=1`) with `PRAGMA journal_mode=WAL`, `PRAGMA synchronous=FULL`, `PRAGMA busy_timeout=30000`, `PRAGMA foreign_keys=ON`, and serialized `BEGIN IMMEDIATE` write transactions.
- **Durability.** SQLite is authoritative. Each accepted operation appends to `annotation_events`. The fsynced NDJSON mirror is checked at startup, repaired from SQLite after failures, and any mismatched file is preserved for review. Rolling snapshots cover SQLite only. See the off-host procedure below.
- **Minimal dependencies and strict security:** FastAPI + SQLite + vanilla ES modules (no database daemon, no JS bundler, no external CDN). Strict CSP (`default-src 'self'`, zero `'unsafe-inline'`), signed `HttpOnly` `SameSite=Strict` admin cookie, constant-time token comparison, fail-closed `Origin`/`Sec-Fetch-Site` CSRF checks (with trusted `X-Forwarded-Host` support), and per-IP failed-login rate limiting.
- **Automatic `.env` loading:** Both `python -m app.main` and `scripts/seed_eu27_campaign.py` load `.env` from the repository root automatically without overriding already-set process environment variables.

---

## Local development quick start

```bash
cp .env.example .env
uv run python -m scripts.initialize_storage  # once, new installations only
uv run python -m app.main
```

- Labeler UI: `http://127.0.0.1:8765/`
- Admin dashboard: `http://127.0.0.1:8765/admin` (if `LABELER_ADMIN_TOKEN` is unset, an initial token is auto-generated at `data/.admin_token` with `chmod 600`)

### Signing in and upgrading

Each participant should use one unique name across campaigns. The first session registers that name with a password of at least four characters. Case and whitespace variants of the name refer to the same person. The password has no composition rules. A signed HttpOnly cookie grants one attempt at a time in a browser profile. Use **Switch user** on shared machines and separate profiles for simultaneous raters. Use HTTPS and set `LABELER_SECURE_COOKIES=1` on the server. This is lightweight protection for a trusted group. It cannot stop one person registering several names.

Never run initialization as part of service startup. Use one server worker. Never downgrade a migrated database in place or run mixed versions. A writer guard rejects incompatible event inserts. If startup reports missing data, duplicate revisions, divergent history or inconsistent current answers, stop all writers. Preserve SQLite with its WAL and SHM, journals including previous copies, snapshots, media, GitHub history and any browser downloads. Reconcile offline against a copy, then test the restored version before restarting. Never remove evidence to bypass the checks.

Before upgrading, have raters finish saves, close old tabs, stop the service and copy the complete data directory and any external exemplars to protected storage. Keep that copy for rollback. The first startup migrates drafts and restores a preceding submitted revision where the event history records one. Review historical edits with the raters. Earlier valid-looking autosaves cannot be distinguished reliably from deliberate confirmations. Resolve old browser-only drafts before switching to the new public IDs.

Existing names are locked until assigned a password. With the service stopped, use the same OS user and environment as the application. This command can also preassign a name or reset a password. It prompts twice, invalidates the previous grant and snapshots the database.

```bash
# Local development
uv run --frozen python -m scripts.set_labeler_password "Anna K."

# Bare-metal systemd deployment (with rural-labeler.service stopped)
cd /opt/rural-eu-image-labeling-tool
sudo -u labeler /opt/rural-eu-image-labeling-tool/.venv/bin/python -m scripts.set_labeler_password "Anna K."
```

### Interpretation and API changes

- Session lookup and start require a `password`. Keep the cookie for subsequent requests. Use the workspace `image_id` and send `base_revision` from the latest draft or confirmed row, or zero for new work. Use a fresh `client_request_id` per operation and reuse it only for an identical retry. HTTP 409 means the operation conflicts with stored state. Download unsaved edits before discarding them and reloading.
- Workspace `annotations` contains confirmations. `drafts` contains working copies. A change to a confirmed answer remains a draft until confirmed again. For multiple features send a selected `dominant_code` or explicitly set `dominant_tie=true` on confirmation.
- JSON 1.1 and Parquet default to the latest confirmed answer per image per attempt. Select **Include working drafts** or append `include_drafts=true` for review. This can add a second row for the same image and attempt. NDJSON includes the full event history through a fixed ledger watermark. All three are private admin data.
- The raw response retains `QA00`. Feature counts follow the campaign taxonomy exclusions. Batch completion counts confirmations across assigned attempts. Campaign coverage counts unique images. Independent raters are counted by normalized name. Pace uses the stored elapsed time at first confirmation, including resumed draft intervals where available. Historical times may reflect earlier edits.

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

Follow these steps to deploy a blind annotation campaign (for example, the certified `2,020`-image Continental Europe Chunk-1 package `ruralsense_chunk1_2020_v324.zip` = `2,000` `EVAL_LOCKED` + `20` external anchors with `manifest.csv`) on Ubuntu/Debian.

**Recommended small-VM sizing (Hetzner Cloud, 2026):** `CX23` (x86, 2 vCPU, 4 GB RAM, 40 GB NVMe SSD, 20 TB traffic, €5.99/mo net) or `CAX11` (ARM64 Ampere Altra, 2 vCPU, 4 GB RAM, 40 GB NVMe, €6.49/mo net) if `CX23` is unavailable. 4 GB RAM and local NVMe comfortably serve 10–30 concurrent labelers with fast image serving and out-of-band backups.

### 1. Create the service user and install dependencies

```bash
curl -LsSf https://astral.sh/uv/install.sh | sh
export PATH="$HOME/.local/bin:$PATH"
sudo useradd --system --no-create-home --shell /usr/sbin/nologin labeler

sudo mkdir -p /opt/rural-eu-image-labeling-tool
sudo chown "$USER:$USER" /opt/rural-eu-image-labeling-tool
git clone https://github.com/do-me/rural-eu-image-labeling-tool.git /opt/rural-eu-image-labeling-tool
cd /opt/rural-eu-image-labeling-tool
uv sync --frozen --python /usr/bin/python3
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
LABELER_REQUIRE_PARTICIPANT_ORIGIN=1
LABELER_ALLOW_SELF_REGISTRATION=0
LABELER_MAX_BATCH_ALLOCATION=250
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

> **Important:** Never copy private crosswalk files (`PRIVATE_chunk1_2020_master_manifest.parquet`, `PRIVATE_key_crosswalk.csv`) onto the labeling server so annotation stays strictly blind.

```bash
scp /path/to/ruralsense_chunk1_2020_v324.zip user@your-server:/tmp/ruralsense_chunk1_2020_v324.zip
```

### 4. Seed the campaign into SQLite and create labeler accounts

For an empty installation only, run `sudo -u labeler .venv/bin/python -m scripts.initialize_storage` from `/opt/rural-eu-image-labeling-tool` before seeding.

```bash
cd /opt/rural-eu-image-labeling-tool
sudo -u labeler /opt/rural-eu-image-labeling-tool/.venv/bin/python \
  /opt/rural-eu-image-labeling-tool/scripts/seed_eu27_campaign.py \
  --pkg-zip /tmp/ruralsense_chunk1_2020_v324.zip \
  --expected-count 2020 \
  --campaign-id ruralsense-chunk1-v324 \
  --campaign-name "RuralSense Europe Chunk 1 (v3.2.4)" \
  --description "Stratified Continental Europe Chunk-1 blind benchmark (2,000 EVAL_LOCKED + 20 anchors)"
```

`seed_eu27_campaign.py` supports both `--pkg-zip` (flat `manifest.csv` / `manifest.json` + images) and `--pkg-dir` (extracted directory or legacy `images_blind/` + `blind_annotation_manifest.json`). For flat manifest-less multi-rater calibration ZIPs (such as `calibration_sprint_100_v324.zip` with 3+ raters labeling every image), pass `--allow-no-manifest --allow-overlap` (or upload the `.zip` via `/admin` with **Allow extra overlap** checked). Run the importer with the application stopped. Keep the package until you verify the expected image count and test the backup. Missing, damaged, or duplicate entries abort the import. Re-running verifies an existing campaign against the supplied manifest, overlap mode, flags, and file hashes.

Because Step 2 sets `LABELER_ALLOW_SELF_REGISTRATION=0`, pre-create each labeler account before starting the service (repeat for each rater; for later additions or password resets, stop `rural-labeler.service` first — or set `LABELER_ALLOW_SELF_REGISTRATION=1` with `LABELER_INVITE_CODE` to allow shared-code self-registration):

```bash
cd /opt/rural-eu-image-labeling-tool
sudo -u labeler /opt/rural-eu-image-labeling-tool/.venv/bin/python -m scripts.set_labeler_password "Anna K."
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
    proxy_read_timeout 1800s;
    proxy_send_timeout 1800s;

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

Local storage works on its own. **Only a verified independent copy can preserve labels after total host loss.** Check `/api/health` for HTTP 503 on media mismatch, quarantine, sync failure or pending local repairs. Alert on increasing `github_pending_events`, low free space and stale backups. Each new campaign, every `LABELER_BACKUP_EVERY_N_SAVES` events (default 25) and an hour of outstanding changes trigger a local SQLite snapshot. The service checks once per minute. Idle time alone does not rotate copies. Only request-owned temporary uploads are removed. Check interrupted staging files manually with the service stopped.

#### Browser recovery

Use a private OS profile per reviewer with persistent site storage. Edits and pending requests contain study data. Avoid private browsing, clearing site data and sharing profiles. Browser storage can be denied, evicted or lost with the device. If a local write fails, keep the tab open, download the edits and restore storage before retrying. An explicit discard removes the current copy. A browser crash before storage accepts an edit can lose that edit. The static preview is for demonstration only.

Pending requests retry in order while the workspace is open, on reconnect and on resuming the same attempt in the same profile. A receipt must match the request, session, image, revision and status and include an event ID. A later edit stays separate from a pending confirmation. A conflicting revision requires review. Download all offered copies, including those for released images, and reconcile with the administrator. The client cannot retry while closed or signed out.

#### Optional automatic sync of label results to GitHub

Leave all `LABELER_GITHUB_*` settings empty to disable uploads. To enable them, create a **dedicated private** GitHub repository with a README on `main`. Keep it private, disable Actions and third-party integrations there, restrict collaborators and prohibit branch deletion and force pushes. Use a single deployment per repository. Only enable after approving storage of reviewer names, session and image identifiers, photo digests, notes, drafts and confirmed answers there. Git history retains previous values. The uploader excludes passwords, password hashes, cookies, photographs and crosswalks.

Create a fine-grained token scoped to that repository alone with Contents read/write and metadata read. Obtain the numeric ID with `gh api repos/OWNER/REPOSITORY --jq .id`. Configure the service environment or protected `.env`, then restart.

```env
LABELER_GITHUB_REPO=OWNER/REPOSITORY
LABELER_GITHUB_REPO_ID=12345678
LABELER_GITHUB_TOKEN=REPLACE_WITH_SCOPED_TOKEN
LABELER_GITHUB_MODE=strict
```

- **strict** is the default when configured. SQLite commits first. The server verifies the private repository ID and compares remote Git blob IDs with the local ledger before returning a successful save, including on duplicate retries. During an outage the committed row may appear in exports and progress while verification is pending. The workspace marks pending answers. Startup requires GitHub access. Each save holds the writer lock during several GitHub requests. Latency and API limits can delay collection. Test the expected workload first.
- **background** acknowledges local commits immediately and checks GitHub at startup and roughly every minute. Outages leave a backlog in SQLite. Host loss can lose all unverified work. A conflicting remote history stops writes in either mode.

Verify `github_mode` and zero pending events after a test confirmation. Clone the private repo on a separate machine and check the matching request ID in `results/*.jsonl`. Files contain ordered, contiguous event ranges. The [GitHub Contents API](https://docs.github.com/en/rest/repos/contents#create-or-update-file-contents) creates new batches. The [Git trees API](https://docs.github.com/en/rest/git/trees#get-a-tree) verifies the remote history. The app refuses incomplete trees. Monitor repository size, rate limits and token expiry. This is a label archive. Keep complete backups for accounts, assignments, taxonomy and media.

After a host loss, preserve a clone of the archive and restore the latest full bundle offline. Compare every shared event, image hash and participant attempt before restarting. Recover later answers from the ordered JSON lines by session and image, retaining the latest submitted revision and any later draft separately. Reconcile later sessions and assignments manually with the administrator. The app deliberately refuses to overwrite a newer archive. No automatic import runs on startup.

#### Optional complete bundles

Run from the repository root with the service environment. Mount a dedicated, private backup directory outside the data tree, preferably on another host. Confirm the mount before each scheduled run. The job verifies the files at the destination, compares prior histories and all expected campaign IDs, reuses unchanged photographs via hard links and keeps 24 verified bundles by default. Schedule one job at a time at least hourly and after imports and credential changes. Repeat `--campaign` for every campaign including archived ones. Alert on any failure, an unexpected printed watermark, low space or stale last success. Keep separate immutable copies against administrative mistakes or shared storage failure. Never edit linked files in place.

```bash
cd /opt/rural-eu-image-labeling-tool && mountpoint -q /private/backup-root &&
  sudo -u labeler /opt/rural-eu-image-labeling-tool/.venv/bin/python -m scripts.rotate_backups /private/backup-root --campaign ruralsense-chunk1-v324 --retain 24
```

For Compose run the job against the service volume. Give UID 10001 access to the backup mount. A host CLI using a different data directory can back up the wrong study.

```bash
mountpoint -q /private/backup-root &&
  docker compose run --rm -v /private/backup-root:/backup labeler python -m scripts.rotate_backups /backup --campaign ruralsense-chunk1-v324
```

The bundle includes a consistent SQLite snapshot, all referenced campaign photos, the active exemplars and SHA-256 checksums. Protect it like the live database, including password hashes. Store configuration, keys and private crosswalks separately. The downloadable SQLite snapshot alone cannot serve photographs.

On a clean restore host, run `sudo -u labeler /opt/rural-eu-image-labeling-tool/.venv/bin/python -m scripts.backup_campaigns --verify /path/to/bundle` from `/opt/rural-eu-image-labeling-tool` **before** starting the service. Copy the verified bundle into an empty `LABELER_DATA_DIR`. Restore the environment and point the exemplars override at the restored exemplars or unset it. Start one worker, check health, resume an attempt, load photos and compare the exported watermark with `checksums.json`. SQLite rebuilds the journal. Keep any later journal separately for reconciliation. It cannot reconstruct missing assignments, accounts or assets.

#### Off-hot-path sync to Nextcloud Storage Share (zero app slowdown)

Never mount Nextcloud WebDAV directly as `LABELER_DATA_DIR`: SQLite WAL requires local NVMe locking and remote WebDAV latency stalls saves. Instead, keep the live app on local NVMe and mirror verified snapshots out-of-band on a low-priority `systemd` timer (`Nice=15`, `IOSchedulingClass=idle`) using `scripts/sync_nextcloud_backups.py` and `rclone`:

1. Install `rclone`, create a protected config path owned by the `--no-create-home` `labeler` service user, and configure a WebDAV remote (using a Nextcloud App Password):

```bash
sudo apt-get update && sudo apt-get install -y rclone
sudo install -d -o labeler -g labeler -m 700 /etc/rural-labeler /var/backups/rural-labeler
sudo -u labeler rclone --config /etc/rural-labeler/rclone.conf config
sudo chmod 600 /etc/rural-labeler/rclone.conf
```

2. Set `RCLONE_CONFIG=/etc/rural-labeler/rclone.conf` and `LABELER_NEXTCLOUD_REMOTE=nextcloud:WORK/rural-labeler-backups` in `.env`.
3. Install and enable the 15-minute timer (for large 2,000-image campaigns on a 2-vCPU VM, prefer seeding via `scripts/seed_eu27_campaign.py` over browser ZIP upload):

```bash
sudo cp /opt/rural-eu-image-labeling-tool/deploy/rural-labeler-nextcloud-sync.{service,timer} /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now rural-labeler-nextcloud-sync.timer
```

How it avoids slowing down the app or losing recovery points:
- Runs `Settings.from_env(read_only=True)` and opens SQLite `?mode=ro` (filesystem `ReadWritePaths` lets SQLite coordinate WAL `-shm` locks with zero writes to DB pages).
- Skips completely with zero I/O when `(event_watermark, storage_version, campaign_ids)` have not changed since the last sync, and tracks `storage_version` so password resets, sessions, and flag updates also sync.
- Uses an exclusive non-blocking lock (`flock`) so overlapping runs never pile up, and reuses the latest verified local bundle during Nextcloud outages so repeated retries never evict older local recovery points.
- Hardlinks unchanged `campaigns/` and `exemplars/` files locally; syncs `campaigns/` (`rclone copy --size-only`) and mutable `exemplars/` (`rclone copy`) once per media digest change, then verifies both with `rclone check --one-way --size-only`.
- Uploads only `annotations.sqlite` + `checksums.json` into timestamped + watermarked remote folders (`snapshots/labeler-YYYYMMDDTHHMMSSZ-wmNNNNNNNNNNNN/`) using `--filter` rules and bounded `rclone` network timeouts, surviving fresh VM rebuilds without pruning post-restore snapshots.
- To restore from Nextcloud, merge `<remote>/snapshots/<latest>/{annotations.sqlite,checksums.json}` with `<remote>/media/{campaigns,exemplars}` into one folder and run `sudo -u labeler /opt/rural-eu-image-labeling-tool/.venv/bin/python -m scripts.backup_campaigns --verify /path/to/restored-bundle` from `/opt/rural-eu-image-labeling-tool`.

## Docker

```bash
cp .env.example .env
# Set LABELER_ADMIN_TOKEN in .env
docker compose build
docker compose run --rm labeler python -m scripts.initialize_storage  # only on a new volume
docker compose up -d
```

## Running tests

```bash
uv run --frozen pytest -v
npm install --no-save --no-package-lock playwright@1.62.1
npx playwright install chromium
PYTHONPATH=. uv run --frozen python tests/run_browser.py
```
