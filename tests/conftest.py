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

    def settings(data_dir_override=None):
        cfg = original(data_dir_override)
        if data_dir_override and not cfg.db_path.exists():
            initialize(cfg)
        return cfg

    monkeypatch.setattr(Settings, "from_env", staticmethod(settings))
