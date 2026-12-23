"""Application configuration and directory layout."""

from __future__ import annotations

import hashlib
import os
import secrets
from dataclasses import dataclass
from pathlib import Path

PACKAGE_DIR = Path(__file__).resolve().parent
REPO_ROOT = PACKAGE_DIR.parent
STATIC_DIR = PACKAGE_DIR / "static"
DEFAULT_TAXONOMY_PATH = PACKAGE_DIR / "defaults" / "taxonomy_v3_2_4.json"


def load_dotenv_if_present(env_path: Path | None = None) -> None:
    """Load KEY=VALUE pairs from .env without overriding already-set process env vars."""
    path = env_path or (REPO_ROOT / ".env")
    if not path.is_file():
        return
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except OSError:
        return
    for raw_line in lines:
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        if line.startswith("export "):
            line = line[7:].strip()
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip()
        if not key or key in os.environ:
            continue
        if len(value) >= 2 and value[0] == value[-1] and value[0] in ("'", '"'):
            value = value[1:-1]
        os.environ[key] = value


def env_int(name: str, default: int, minimum: int = 1) -> int:
    raw = os.environ.get(name, "").strip()
    if not raw:
        return default
    try:
        return max(minimum, int(raw))
    except ValueError:
        return default


def env_bool(name: str, default: bool) -> bool:
    raw = os.environ.get(name, "").strip().lower()
    if not raw:
        return default
    if raw in {"1", "true", "yes", "on"}:
        return True
    if raw in {"0", "false", "no", "off"}:
        return False
    return default


def _env_set(name: str) -> frozenset[str]:
    raw = os.environ.get(name, "").strip()
    if not raw:
        return frozenset()
    return frozenset(part.strip() for part in raw.split(",") if part.strip())


def _resolve_admin_token(data_dir: Path) -> tuple[str, bool]:
    env_token = os.environ.get("LABELER_ADMIN_TOKEN", "").strip()
    if env_token:
        return env_token, False

    token_file = data_dir / ".admin_token"
    if token_file.is_file():
        saved = token_file.read_text(encoding="utf-8").strip()
        if saved:
            return saved, False

    generated = secrets.token_urlsafe(32)
    fd = os.open(token_file, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        fh.write(generated + "\n")
    return generated, True


@dataclass(frozen=True)
class Settings:
    data_dir: Path
    db_path: Path
    journal_path: Path
    backups_dir: Path
    campaigns_dir: Path
    exemplars_dir: Path
    tmp_dir: Path
    admin_token: str
    admin_token_generated: bool
    session_secret: bytes
    secure_cookies: bool
    trusted_proxies: frozenset[str]
    backup_every_n_saves: int
    max_backups: int
    max_upload_image_bytes: int
    max_upload_zip_bytes: int
    max_upload_files: int
    allow_self_registration: bool = True
    invite_code: str = ""
    max_batch_allocation: int = 0
    require_participant_origin: bool = False

    @classmethod
    def from_env(
        cls, data_dir_override: Path | None = None, *, read_only: bool = False
    ) -> Settings:
        load_dotenv_if_present()
        raw_env_dir = os.environ.get("LABELER_DATA_DIR", "").strip()
        raw_dir = data_dir_override or Path(raw_env_dir or str(REPO_ROOT / "data"))
        data_dir = raw_dir.expanduser().resolve()
        journal_dir = data_dir / "journal"
        backups_dir = data_dir / "backups"
        campaigns_dir = data_dir / "campaigns"
        tmp_dir = data_dir / ".tmp"
        env_exemplars = os.environ.get("LABELER_EXEMPLARS_DIR", "").strip()
        exemplars_dir = (
            Path(env_exemplars).expanduser().resolve()
            if env_exemplars
            else (data_dir / "exemplars")
        )

        for directory in (data_dir, journal_dir, backups_dir, campaigns_dir, tmp_dir):
            if directory.is_symlink():
                raise RuntimeError("Symlinked storage directories are unsafe")
            if not read_only:
                directory.mkdir(parents=True, exist_ok=True)

        if read_only:
            env_token = os.environ.get("LABELER_ADMIN_TOKEN", "").strip()
            token_file = data_dir / ".admin_token"
            admin_token = env_token or (
                token_file.read_text(encoding="utf-8").strip()
                if token_file.is_file()
                else ""
            )
            generated = False
        else:
            admin_token, generated = _resolve_admin_token(data_dir)
        raw_secret = os.environ.get("LABELER_SESSION_SECRET", "").strip()
        session_secret = (
            raw_secret.encode("utf-8")
            if raw_secret
            else hashlib.sha256(
                f"rural-labeler-cookie:{admin_token}".encode("utf-8")
            ).digest()
        )

        return cls(
            data_dir=data_dir,
            db_path=data_dir / "annotations.sqlite",
            journal_path=journal_dir / "annotation_events.ndjson",
            backups_dir=backups_dir,
            campaigns_dir=campaigns_dir,
            exemplars_dir=exemplars_dir,
            tmp_dir=tmp_dir,
            admin_token=admin_token,
            admin_token_generated=generated,
            session_secret=session_secret,
            secure_cookies=env_bool("LABELER_SECURE_COOKIES", False),
            trusted_proxies=_env_set("LABELER_TRUSTED_PROXIES"),
            backup_every_n_saves=env_int("LABELER_BACKUP_EVERY_N_SAVES", 25, minimum=1),
            max_backups=env_int("LABELER_MAX_BACKUPS", 20, minimum=1),
            max_upload_image_bytes=env_int(
                "LABELER_MAX_UPLOAD_IMAGE_BYTES", 25 * 1024 * 1024
            ),
            max_upload_zip_bytes=env_int(
                "LABELER_MAX_UPLOAD_ZIP_BYTES", 1024 * 1024 * 1024
            ),
            max_upload_files=env_int("LABELER_MAX_UPLOAD_FILES", 10_000),
            allow_self_registration=env_bool("LABELER_ALLOW_SELF_REGISTRATION", True),
            invite_code=os.environ.get("LABELER_INVITE_CODE", "").strip(),
            max_batch_allocation=env_int("LABELER_MAX_BATCH_ALLOCATION", 0, minimum=0),
            require_participant_origin=env_bool(
                "LABELER_REQUIRE_PARTICIPANT_ORIGIN", False
            ),
        )
