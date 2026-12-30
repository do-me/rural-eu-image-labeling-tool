"""Publish verified, bounded backup bundles to a dedicated filesystem."""

import argparse
import json
import os
import re
import shutil
import sqlite3
import stat
from pathlib import Path
from tempfile import TemporaryDirectory

from app.config import Settings
from app.db_schema import fsync_dir
from app.history import check_snapshot
from app.tutorial import resolve_exemplars_dir
from scripts.backup_campaigns import (
    create_backup,
    open_snapshot,
    snapshot_path,
    verify_backup,
)


def rotate(cfg, root, expected, retain=24):
    if retain < 2 or not expected or not root.is_dir() or root.is_symlink():
        raise ValueError(
            "Provide a dedicated backup directory, campaign IDs and at least two slots"
        )
    if cfg.data_dir.is_relative_to(root.resolve()) or cfg.exemplars_dir.is_relative_to(
        root.resolve()
    ):
        raise ValueError("Backup root overlaps live storage")
    bundles = sorted(
        (
            p
            for p in root.iterdir()
            if re.fullmatch(r"labeler-[0-9]{12}", p.name) and not p.is_symlink()
        ),
        reverse=True,
    )
    verified_inodes: dict[tuple[int, int, int, int], str] = {}
    previous = bundles[0] if bundles else None
    if previous:
        verify_backup(previous, verified_inodes)
    db_bytes = cfg.db_path.stat().st_size
    wal_path = cfg.db_path.with_name(cfg.db_path.name + "-wal")
    try:
        db_bytes += wal_path.stat().st_size
    except FileNotFoundError:
        pass
    exemplars = resolve_exemplars_dir(cfg.exemplars_dir).resolve()
    media_bytes = 0
    for tree, prev_sub in (
        (cfg.campaigns_dir, previous / "campaigns" if previous else None),
        (exemplars, previous / "exemplars" if previous else None),
    ):
        if not tree.is_dir():
            continue
        for p in tree.rglob("*"):
            try:
                st = p.lstat()
            except FileNotFoundError:
                continue
            if not stat.S_ISREG(st.st_mode):
                continue
            if prev_sub is not None:
                rel = p.relative_to(tree)
                try:
                    prev_st = (prev_sub / rel).lstat()
                    if stat.S_ISREG(prev_st.st_mode) and prev_st.st_size == st.st_size:
                        continue
                except FileNotFoundError:
                    pass
            media_bytes += st.st_size
    if shutil.disk_usage(root).free < max(100 * 1024**2, 2 * db_bytes) + media_bytes:
        raise OSError("Insufficient backup storage reserve")
    number = int(previous.name.split("-")[1]) + 1 if previous else 1
    with TemporaryDirectory(dir=root, prefix=".partial-") as staging:
        temp = Path(staging) / "bundle"
        create_backup(cfg, temp, previous, verified_inodes)
        manifest = json.loads((temp / "checksums.json").read_text())
        if sorted(expected) != manifest["campaign_ids"]:
            raise ValueError("Backup campaign IDs differ from expected deployment")
        with open_snapshot(temp) as conn:
            conn.row_factory = sqlite3.Row
            for prior in bundles:
                verify_backup(prior, verified_inodes)
                allowed = set(
                    json.loads((prior / "checksums.json").read_text())["sha256"]
                ) | {"checksums.json"}
                if any(
                    p.is_symlink()
                    or (p.is_file() and str(p.relative_to(prior)) not in allowed)
                    for p in prior.rglob("*")
                ):
                    raise ValueError("Unexpected content in backup directory")
                check_snapshot(conn, snapshot_path(prior))

        for directory, _, files in os.walk(temp, topdown=False):
            for name in files:
                with (Path(directory) / name).open("rb") as stream:
                    os.fsync(stream.fileno())
            fsync_dir(Path(directory))
        dest = root / f"labeler-{number:012}"
        temp.rename(dest)
    fsync_dir(root)
    verify_backup(dest, verified_inodes)
    for old in bundles[retain - 1 :]:
        shutil.rmtree(old)
    return dest, manifest["event_watermark"]


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("--campaign", action="append", required=True)
    parser.add_argument("--retain", type=int, default=24)
    args = parser.parse_args()
    print(
        rotate(Settings.from_env(read_only=True), args.root, args.campaign, args.retain)
    )
