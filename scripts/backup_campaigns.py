"""Create or verify a standalone backup of the database and immutable media."""

import argparse
import hashlib
import json
import shutil
import sqlite3
from contextlib import closing
from pathlib import Path

from app.config import Settings
from app.history import check_answers
from app.recovery import campaign_ids, event_watermark, version
from app.tutorial import resolve_exemplars_dir


def checksum(path: Path) -> str:
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def snapshot_path(directory: Path):
    return directory / "annotations.sqlite"


def open_snapshot(directory: Path):
    uri = snapshot_path(directory).resolve().as_uri() + "?immutable=1&mode=ro"
    return closing(sqlite3.connect(uri, uri=True))


def photos(conn):
    for campaign, filename, digest in conn.execute(
        "SELECT campaign_id,stored_relpath,coalesce(media_sha256,sha256) FROM campaign_images"
    ):
        relative = Path("campaigns") / campaign / "images" / filename
        if relative.is_absolute() or ".." in relative.parts:
            raise ValueError(f"Invalid campaign media path {relative}")
        yield relative, digest


def _file_digest_cached(
    path: Path, verified_inodes: dict[tuple[int, int, int, int], str] | None
) -> str:
    if verified_inodes is None:
        return checksum(path)
    st = path.stat()
    key = (st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns)
    digest = verified_inodes.get(key)
    if digest is None:
        digest = checksum(path)
        verified_inodes[key] = digest
    return digest


def verify_backup(
    directory: Path,
    verified_inodes: dict[tuple[int, int, int, int], str] | None = None,
) -> None:
    manifest = json.loads((directory / "checksums.json").read_text())
    hashes = manifest["sha256"]
    if "annotations.sqlite" not in hashes:
        raise ValueError("Missing SQLite checksum")
    for filename, expected in hashes.items():
        path = (directory / filename).resolve()
        if (
            not path.is_relative_to(directory.resolve())
            or _file_digest_cached(path, verified_inodes) != expected
        ):
            raise ValueError(f"Invalid backup file {filename}")
    with open_snapshot(directory) as conn:
        conn.row_factory = sqlite3.Row
        check_answers(conn)
        if conn.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
            raise ValueError("SQLite integrity check failed")
        if (
            "campaign_ids" in manifest
            and sorted(campaign_ids(conn)) != manifest["campaign_ids"]
        ):
            raise ValueError("Unexpected campaign identity")
        if event_watermark(conn) != manifest["event_watermark"]:
            raise ValueError("Ledger watermark does not match backup")
        for path, digest in photos(conn):
            if hashes.get(str(path)) != digest:
                raise ValueError(f"Missing or damaged campaign media {path}")


def _copy_or_link_tree(
    src_root: Path,
    dst_root: Path,
    previous: Path | None,
    verified_inodes: dict[tuple[int, int, int, int], str] | None,
) -> None:
    dst_root.mkdir(parents=True, exist_ok=True)
    prev_root = (previous / dst_root.name) if previous else None
    for src in src_root.rglob("*"):
        rel = src.relative_to(src_root)
        target = dst_root / rel
        if src.is_dir():
            target.mkdir(parents=True, exist_ok=True)
            continue
        if not src.is_file():
            continue
        target.parent.mkdir(parents=True, exist_ok=True)
        prev_file = (prev_root / rel) if prev_root else None
        if (
            prev_file is not None
            and prev_file.is_file()
            and not prev_file.is_symlink()
            and _file_digest_cached(prev_file, verified_inodes)
            == _file_digest_cached(src, verified_inodes)
        ):
            target.hardlink_to(prev_file)
        else:
            shutil.copyfile(src, target)


def create_backup(
    cfg: Settings,
    directory: Path,
    previous: Path | None = None,
    verified_inodes: dict[tuple[int, int, int, int], str] | None = None,
) -> None:
    directory = directory.resolve()
    exemplars = resolve_exemplars_dir(cfg.exemplars_dir).resolve()
    if directory.is_relative_to(exemplars) or directory.is_relative_to(cfg.data_dir):
        raise ValueError(
            "Choose a destination outside the application data directory and exemplars"
        )
    directory.mkdir(mode=0o700, parents=True, exist_ok=False)
    uri = cfg.db_path.resolve().as_uri() + "?mode=ro"
    with (
        closing(sqlite3.connect(uri, uri=True, timeout=30.0)) as src,
        closing(sqlite3.connect(snapshot_path(directory), timeout=30.0)) as dst,
    ):
        src.execute("PRAGMA busy_timeout = 30000")
        dst.execute("PRAGMA busy_timeout = 30000")
        src.backup(dst, pages=256, sleep=0.01)
        dst.execute("PRAGMA journal_mode=DELETE")
    with open_snapshot(directory) as conn:
        campaigns = sorted(campaign_ids(conn))
        watermark = event_watermark(conn)
        storage_ver = int(version(conn))
        for relative, digest in photos(conn):
            target = directory / relative
            target.parent.mkdir(parents=True, exist_ok=True)
            if (
                previous
                and (previous / relative).is_file()
                and _file_digest_cached(previous / relative, verified_inodes) == digest
            ):
                target.hardlink_to(previous / relative)
            else:
                shutil.copyfile(cfg.data_dir / relative, target)
    _copy_or_link_tree(exemplars, directory / "exemplars", previous, verified_inodes)
    hashes = {
        str(p.relative_to(directory)): _file_digest_cached(p, verified_inodes)
        for p in directory.rglob("*")
        if p.is_file()
    }
    manifest = {
        "campaign_ids": campaigns,
        "event_watermark": watermark,
        "storage_version": storage_ver,
        "sha256": hashes,
    }
    (directory / "checksums.json").write_text(json.dumps(manifest, indent=2))
    verify_backup(directory, verified_inodes)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    parser.add_argument("--verify", action="store_true")
    args = parser.parse_args()
    if args.verify:
        verify_backup(args.directory)
    else:
        create_backup(Settings.from_env(read_only=True), args.directory)
    print(f"Verified backup at {args.directory}")


if __name__ == "__main__":
    main()
