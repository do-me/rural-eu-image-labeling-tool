"""Run from the repository root with python -m scripts.set_labeler_password NAME."""

import argparse
from getpass import getpass

from app.config import Settings
from app.db import Database
from app.db_schema import normalize_labeler_name
from app.participants import password_record


def main() -> None:
    parser = argparse.ArgumentParser(description="Set or reset a labeler's password")
    parser.add_argument("name")
    key, _ = normalize_labeler_name(parser.parse_args().name)
    cfg = Settings.from_env()
    db = Database(
        cfg.db_path,
        cfg.journal_path,
        cfg.backups_dir,
        cfg.backup_every_n_saves,
        cfg.max_backups,
    )
    password = getpass("Password (4+ characters): ")
    if password != getpass("Repeat password: "):
        raise SystemExit("Passwords differ.")
    credential = password_record(password)
    with db.write_tx() as conn:
        conn.execute(
            "INSERT INTO participants VALUES (?,?) ON CONFLICT(labeler_key) DO UPDATE SET credential=excluded.credential",
            (key, credential),
        )
    db.create_hot_backup()


if __name__ == "__main__":
    main()
