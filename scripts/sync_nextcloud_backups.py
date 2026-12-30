"""Off-hot-path verified backup sync to Nextcloud Storage Share via rclone."""

from __future__ import annotations

import argparse
import fcntl
import hashlib
import json
import logging
import os
import re
import shutil
import sqlite3
import subprocess
import sys
from contextlib import closing
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from app.config import Settings
from app.db_schema import fsync_dir
from app.recovery import campaign_ids, event_watermark, version
from scripts.backup_campaigns import verify_backup
from scripts.rotate_backups import rotate

logger = logging.getLogger(__name__)

REMOTE_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]*:[A-Za-z0-9_./-]*$")
LOCAL_BUNDLE_RE = re.compile(r"^labeler-[0-9]{12}$")
REMOTE_TS_BUNDLE_RE = re.compile(r"^labeler-[0-9]{8}T[0-9]{6}Z-wm[0-9]{12}$")
REMOTE_STAGING_PREFIX = "_staging-"
BWLIMIT_RE = re.compile(r"^[0-9]+(?:\.[0-9]+)?[kKmMgG]?$")
RCLONE_NET_FLAGS = (
    "--contimeout",
    "15s",
    "--timeout",
    "2m",
    "--retries",
    "2",
    "--low-level-retries",
    "2",
    "--retries-sleep",
    "5s",
)
MAX_PRUNES_PER_RUN = 10
SNAP_FILTERS = (
    "--max-depth",
    "1",
    "--filter",
    "+ /annotations.sqlite",
    "--filter",
    "+ /checksums.json",
    "--filter",
    "- *",
)


@dataclass(frozen=True)
class UploadTarget:
    remote: str
    bwlimit: str
    remote_retain: int
    rclone_bin: str
    dry_run: bool


def validate_remote(remote: str) -> str:
    cleaned = remote.strip().rstrip("/")
    if not cleaned or not REMOTE_RE.fullmatch(cleaned) or ".." in cleaned.split("/"):
        raise ValueError("Remote must look like 'nextcloud:WORK/rural-labeler-backups'")
    return cleaned


def validate_bwlimit(bwlimit: str) -> str:
    cleaned = bwlimit.strip()
    if not cleaned or not BWLIMIT_RE.fullmatch(cleaned):
        raise ValueError(f"Invalid rclone bandwidth limit: {bwlimit!r}")
    return cleaned


def read_live_state(cfg: Settings) -> tuple[int, list[str], int]:
    uri = cfg.db_path.resolve().as_uri() + "?mode=ro"
    with closing(sqlite3.connect(uri, uri=True, timeout=10.0)) as conn:
        conn.execute("PRAGMA busy_timeout = 10000")
        return event_watermark(conn), sorted(campaign_ids(conn)), int(version(conn))


def compute_media_digest(manifest: dict[str, Any]) -> str:
    items = sorted(
        (k, v)
        for k, v in manifest.get("sha256", {}).items()
        if k.startswith(("campaigns/", "exemplars/"))
    )
    return hashlib.sha256(json.dumps(items, separators=(",", ":")).encode()).hexdigest()


def _load_state(path: Path) -> dict[str, Any]:
    try:
        data = json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _save_state_atomic(path: Path, state: dict[str, Any]) -> None:
    tmp = path.with_name(f".{path.name}.tmp.{os.getpid()}")
    payload = (json.dumps(state, indent=2, sort_keys=True) + "\n").encode("utf-8")
    try:
        with tmp.open("wb") as stream:
            stream.write(payload)
            stream.flush()
            os.fsync(stream.fileno())
        tmp.replace(path)
        fsync_dir(path.parent)
    finally:
        tmp.unlink(missing_ok=True)


def _sweep_orphaned_partials(backup_root: Path) -> None:
    for entry in backup_root.iterdir():
        if entry.name.startswith(".partial-") and entry.is_dir() and not entry.is_symlink():
            shutil.rmtree(entry, ignore_errors=True)


def _run_rclone(
    args: list[str], *, rclone_bin: str, dry_run: bool = False, timeout_sec: int = 180
) -> subprocess.CompletedProcess[str]:
    cmd = [rclone_bin, *RCLONE_NET_FLAGS, *args]
    if dry_run:
        return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")
    try:
        return subprocess.run(
            cmd, check=True, capture_output=True, text=True, timeout=timeout_sec
        )
    except subprocess.CalledProcessError as exc:
        detail = (exc.stderr or exc.stdout or "").strip()
        logger.error("rclone failed (%s): %s", exc.returncode, detail[:1000])
        raise


def _prune_remote_snapshots(
    remote_snapshots: str, *, keep_name: str, target: UploadTarget
) -> list[str]:
    listed = _run_rclone(
        ["lsf", "--dirs-only", remote_snapshots],
        rclone_bin=target.rclone_bin,
        dry_run=target.dry_run,
        timeout_sec=120,
    )
    entries = [line.strip().rstrip("/") for line in listed.stdout.splitlines()]
    stale_staging = [n for n in entries if n.startswith(REMOTE_STAGING_PREFIX)]
    to_purge: list[str] = []
    if target.remote_retain >= 2:
        names = sorted(
            (
                name
                for name in entries
                if REMOTE_TS_BUNDLE_RE.fullmatch(name)
                or LOCAL_BUNDLE_RE.fullmatch(name)
            ),
            key=lambda n: (1 if REMOTE_TS_BUNDLE_RE.fullmatch(n) else 0, n),
            reverse=True,
        )
        to_purge = [n for n in names[target.remote_retain :] if n != keep_name]
    pruned: list[str] = []
    for old_name in (stale_staging + to_purge)[:MAX_PRUNES_PER_RUN]:
        _run_rclone(
            ["purge", f"{remote_snapshots}/{old_name}"],
            rclone_bin=target.rclone_bin,
            dry_run=target.dry_run,
            timeout_sec=120,
        )
        if not old_name.startswith(REMOTE_STAGING_PREFIX):
            pruned.append(old_name)
    return pruned


def _select_or_rotate_bundle(
    cfg: Settings,
    backup_root: Path,
    live_state: tuple[int, list[str], int],
    *,
    local_retain: int,
    force: bool,
) -> tuple[Path, dict[str, Any], bool]:
    live_wm, target_campaigns, live_version = live_state
    if not force:
        bundles = sorted(
            (
                p
                for p in backup_root.iterdir()
                if LOCAL_BUNDLE_RE.fullmatch(p.name) and not p.is_symlink()
            ),
            reverse=True,
        )
        if bundles:
            try:
                verify_backup(bundles[0])
                manifest = json.loads(
                    (bundles[0] / "checksums.json").read_text(encoding="utf-8")
                )
                if (
                    manifest.get("event_watermark") == live_wm
                    and manifest.get("campaign_ids") == target_campaigns
                    and manifest.get("storage_version") == live_version
                ):
                    return bundles[0], manifest, True
            except (OSError, ValueError):
                pass
    dest, _ = rotate(cfg, backup_root, target_campaigns, retain=local_retain)
    return (
        dest,
        json.loads((dest / "checksums.json").read_text(encoding="utf-8")),
        False,
    )


def _upload_bundle(
    dest: Path, remote_snap_name: str, target: UploadTarget, *, upload_media: bool
) -> None:
    if upload_media:
        for sub, extra in (("campaigns", ["--size-only"]), ("exemplars", [])):
            src_sub = dest / sub
            if not src_sub.is_dir():
                continue
            remote_sub = f"{target.remote}/media/{sub}"
            _run_rclone(
                [
                    "copy",
                    *extra,
                    "--transfers",
                    "2",
                    "--checkers",
                    "4",
                    "--bwlimit",
                    target.bwlimit,
                    str(src_sub),
                    remote_sub,
                ],
                rclone_bin=target.rclone_bin,
                dry_run=target.dry_run,
                timeout_sec=1800,
            )
            _run_rclone(
                ["check", "--one-way", "--size-only", str(src_sub), remote_sub],
                rclone_bin=target.rclone_bin,
                dry_run=target.dry_run,
                timeout_sec=300,
            )
    remote_staging_dir = (
        f"{target.remote}/snapshots/{REMOTE_STAGING_PREFIX}{remote_snap_name}"
    )
    remote_snap_dir = f"{target.remote}/snapshots/{remote_snap_name}"
    _run_rclone(
        [
            "copy",
            "--transfers",
            "2",
            "--bwlimit",
            target.bwlimit,
            *SNAP_FILTERS,
            str(dest),
            remote_staging_dir,
        ],
        rclone_bin=target.rclone_bin,
        dry_run=target.dry_run,
        timeout_sec=180,
    )
    _run_rclone(
        [
            "check",
            "--one-way",
            "--size-only",
            *SNAP_FILTERS,
            str(dest),
            remote_staging_dir,
        ],
        rclone_bin=target.rclone_bin,
        dry_run=target.dry_run,
        timeout_sec=120,
    )
    _run_rclone(
        ["moveto", remote_staging_dir, remote_snap_dir],
        rclone_bin=target.rclone_bin,
        dry_run=target.dry_run,
        timeout_sec=120,
    )


def _perform_locked_sync(
    cfg: Settings,
    backup_root: Path,
    target: UploadTarget,
    *,
    expected_campaigns: list[str] | None,
    local_retain: int,
    force: bool,
) -> dict[str, Any]:
    live_wm, live_campaigns, live_version = read_live_state(cfg)
    target_campaigns = (
        sorted(expected_campaigns) if expected_campaigns else live_campaigns
    )
    if not target_campaigns:
        return {"synced": False, "reason": "no_campaigns"}
    state_path = backup_root / ".nextcloud_sync_state.json"
    state = _load_state(state_path)
    if (
        not force
        and state.get("remote") == target.remote
        and state.get("event_watermark") == live_wm
        and state.get("storage_version") == live_version
        and state.get("campaign_ids") == target_campaigns
    ):
        return {
            "synced": False,
            "reason": "unchanged",
            "event_watermark": live_wm,
            "storage_version": live_version,
            "bundle": state.get("bundle"),
        }
    dest, manifest, reused_local = _select_or_rotate_bundle(
        cfg,
        backup_root,
        (live_wm, target_campaigns, live_version),
        local_retain=local_retain,
        force=force,
    )
    bundle_wm = int(manifest["event_watermark"])
    bundle_ver = int(manifest.get("storage_version", live_version))
    media_digest = compute_media_digest(manifest)
    upload_media = (
        force
        or state.get("media_digest") != media_digest
        or state.get("remote") != target.remote
    )
    remote_snap_name = (
        f"labeler-{datetime.now(UTC).strftime('%Y%m%dT%H%M%SZ')}-wm{bundle_wm:012d}"
    )
    _upload_bundle(dest, remote_snap_name, target, upload_media=upload_media)
    if not target.dry_run:
        _save_state_atomic(
            state_path,
            {
                "remote": target.remote,
                "bundle": dest.name,
                "remote_snapshot": remote_snap_name,
                "event_watermark": bundle_wm,
                "storage_version": bundle_ver,
                "campaign_ids": target_campaigns,
                "media_digest": media_digest,
            },
        )
    pruned: list[str] = []
    try:
        pruned = _prune_remote_snapshots(
            f"{target.remote}/snapshots", keep_name=remote_snap_name, target=target
        )
    except subprocess.SubprocessError as exc:
        logger.warning("Remote snapshot pruning deferred: %s", exc)
    return {
        "synced": True,
        "dry_run": target.dry_run,
        "bundle": dest.name,
        "remote_snapshot": remote_snap_name,
        "reused_local_bundle": reused_local,
        "event_watermark": bundle_wm,
        "storage_version": bundle_ver,
        "media_uploaded": upload_media,
        "pruned_remote": pruned,
    }


def sync_to_nextcloud(
    cfg: Settings,
    backup_root: Path,
    remote: str,
    *,
    expected_campaigns: list[str] | None = None,
    local_retain: int = 24,
    remote_retain: int = 96,
    bwlimit: str = "10M",
    rclone_bin: str | None = None,
    force: bool = False,
    dry_run: bool = False,
) -> dict[str, Any]:
    """Create a verified local snapshot if changed and upload incrementally to Nextcloud."""
    if local_retain < 2 or (remote_retain != 0 and remote_retain < 2):
        raise ValueError("Retain counts must be at least 2 (or 0 to disable pruning)")
    if not backup_root.is_dir() or backup_root.is_symlink():
        raise ValueError("Provide an existing dedicated local backup directory")
    backup_root = backup_root.resolve()
    exe = rclone_bin or shutil.which("rclone")
    if not exe and not dry_run:
        raise FileNotFoundError("rclone binary not found on PATH")
    target = UploadTarget(
        remote=validate_remote(remote),
        bwlimit=validate_bwlimit(bwlimit),
        remote_retain=remote_retain,
        rclone_bin=exe or "rclone",
        dry_run=dry_run,
    )
    with (backup_root / ".nextcloud_sync.lock").open("a+", encoding="utf-8") as lock_fh:
        try:
            fcntl.flock(lock_fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return {"synced": False, "reason": "locked"}
        _sweep_orphaned_partials(backup_root)
        return _perform_locked_sync(
            cfg,
            backup_root,
            target,
            expected_campaigns=expected_campaigns,
            local_retain=local_retain,
            force=force,
        )


def main() -> None:
    logging.basicConfig(
        level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s"
    )
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("backup_root", type=Path)
    parser.add_argument("--remote", required=True)
    parser.add_argument("--campaign", action="append")
    parser.add_argument("--local-retain", type=int, default=24)
    parser.add_argument("--remote-retain", type=int, default=96)
    parser.add_argument("--bwlimit", default="10M")
    parser.add_argument("--force", action="store_true")
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()
    try:
        result = sync_to_nextcloud(
            Settings.from_env(read_only=True),
            args.backup_root,
            args.remote,
            expected_campaigns=args.campaign,
            local_retain=args.local_retain,
            remote_retain=args.remote_retain,
            bwlimit=args.bwlimit,
            force=args.force,
            dry_run=args.dry_run,
        )
    except (subprocess.CalledProcessError, subprocess.TimeoutExpired) as exc:
        print(
            json.dumps(
                {
                    "synced": False,
                    "reason": "remote_unavailable",
                    "error": type(exc).__name__,
                },
                sort_keys=True,
            )
        )
        sys.exit(1)
    print(json.dumps(result, sort_keys=True))


if __name__ == "__main__":
    main()
