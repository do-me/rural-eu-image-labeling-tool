"""Initialize a new, empty labeler installation once."""

import sqlite3

from app.config import Settings
from app.db_schema import SCHEMA_SQL, fsync_dir


def initialize(cfg):
    roots = (cfg.journal_path.parent, cfg.backups_dir, cfg.campaigns_dir)
    if any(any(p.iterdir()) for p in roots) or any(
        cfg.data_dir.glob("annotations.sqlite*")
    ):
        raise RuntimeError(
            "Storage already contains data. Restore or reconcile it offline."
        )
    cfg.db_path.touch(mode=0o600, exist_ok=False)
    conn = sqlite3.connect(cfg.db_path)
    try:
        conn.executescript("BEGIN;" + SCHEMA_SQL + "COMMIT;")
    finally:
        conn.close()
    fsync_dir(cfg.data_dir)


if __name__ == "__main__":
    initialize(Settings.from_env())
