# Rural EU Image Labeling Tool

Minimal, bare-metal web application for blind human annotation of rural European ground-level photography.

## Design goals

- **Zero data loss:** Single-file SQLite in `WAL` mode (`synchronous=FULL`, `busy_timeout=15000`, `BEGIN IMMEDIATE` write transactions) paired with an immutable append-only `annotation_events` ledger, an out-of-band `os.fsync()` NDJSON journal mirror (`data/journal/annotation_events.ndjson`), client-side idempotency keys (`client_request_id`), offline browser draft recovery, and automatic rolling `sqlite3.Connection.backup()` hot snapshots (`data/backups/`).
- **Zero overwrites for returning labelers:** Entry asks only for a labeler name. If that name already has saved labels in the campaign, the app asks *"Do you want to continue where you left off?"*. Choosing **Continue** resumes at the first unlabeled image; choosing **Start fresh** allocates a new immutable attempt (`attempt_no + 1`) without modifying or deleting prior labels.
- **Minimal bare-metal deployment:** Python + FastAPI + SQLite. No external database daemon, no frontend bundler, no third-party CDN dependencies.
- **Admin dashboard (`/admin`):** Protected by `LABELER_ADMIN_TOKEN` (signed `HttpOnly` cookie, constant-time verification, same-origin mutation check, login rate limit). Live SQLite charts, 1-click full export to **JSON**, **Apache Parquet**, **NDJSON audit log**, **hot SQLite snapshot**, and UI campaign upload (multi-file images or `.zip` archives with Pillow validation and filename preservation).
- **Interactive inspection:** Click the main photograph or **Zoom** to open a wheel-zoomable (`100%` to `500%`) and drag-pannable inspection dialog. Click any inline reference thumbnail on taxonomy cards to expand reference examples.

## Quick start (bare metal)

```bash
cp .env.example .env
# Generate and paste a strong admin token into .env:
python3 -c "import secrets; print(secrets.token_urlsafe(32))"

# Run directly with uv (creates venv automatically, single process for SQLite WAL)
uv run python -m app.main
```

Open:
- Labeler entry: `http://127.0.0.1:8765/`
- Admin panel: `http://127.0.0.1:8765/admin`

Run with `workers=1` (default). SQLite WAL handles concurrent HTTP requests cleanly inside one uvicorn process without cross-process lock contention. Place Caddy or Nginx in front for TLS and set `LABELER_SECURE_COOKIES=1`.

## Systemd (Linux bare metal)

1. Clone into `/opt/rural-eu-image-labeling-tool` and configure `.env`.
2. Install `deploy/rural-labeler.service` into `/etc/systemd/system/`.
3. Enable and start:

```bash
sudo systemctl daemon-reload
sudo systemctl enable --now rural-labeler.service
```

## Docker

```bash
cp .env.example .env
# Set LABELER_ADMIN_TOKEN in .env
docker compose up -d --build
```

## Seeding an existing blind benchmark package

```bash
uv run python scripts/seed_eu27_campaign.py \
  --pkg-dir /path/to/benchmark_annotation_pkg \
  --campaign-id eu27-rural-v311 \
  --campaign-name "EU-27 Rural Benchmark v3.1.1"
```

## Running tests

```bash
uv run --group dev pytest -v
```
