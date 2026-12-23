import pytest

from app.config import Settings
from scripts.initialize_storage import initialize


@pytest.fixture(autouse=True)
def isolated_storage(monkeypatch):
    for name in ("REPO", "TOKEN", "MODE", "REPO_ID"):
        monkeypatch.setenv("LABELER_GITHUB_" + name, "")
    monkeypatch.setenv("LABELER_SECURE_COOKIES", "0")
    monkeypatch.setenv("LABELER_EXEMPLARS_DIR", "")
    original = Settings.from_env

    def settings(data_dir_override=None, *, read_only=False):
        cfg = original(data_dir_override, read_only=read_only)
        if data_dir_override and not read_only and not cfg.db_path.exists():
            initialize(cfg)
        return cfg

    monkeypatch.setattr(Settings, "from_env", staticmethod(settings))
