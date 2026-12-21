import hashlib
import os
import socket
import subprocess
import threading
import time
from pathlib import Path
from tempfile import TemporaryDirectory

import uvicorn
from fastapi.staticfiles import StaticFiles
from PIL import Image

from app.config import Settings
from app.main import create_app
from app.taxonomy import load_default_taxonomy
from scripts.build_demo_site import build_demo_site
from scripts.initialize_storage import initialize


def run():
    for name in ("REPO", "TOKEN", "MODE", "REPO_ID"):
        os.environ["LABELER_GITHUB_" + name] = ""
    os.environ["LABELER_SECURE_COOKIES"] = "0"
    os.environ["LABELER_EXEMPLARS_DIR"] = ""
    with TemporaryDirectory() as root:
        s = Settings.from_env(Path(root))
        initialize(s)
        app = create_app(s)
        preview = Path(root) / "preview"
        build_demo_site(preview)
        app.mount("/preview", StaticFiles(directory=preview, html=True))
        db = app.state.db
        path = s.campaigns_dir / "sample" / "images"
        path.mkdir(parents=True)
        records = []
        for i in range(3):
            file = path / f"{i}.jpg"
            Image.new("RGB", (800, 480), ["green", "blue", "red"][i]).save(file)
            records.append(
                dict(
                    id=f"sample_{i}",
                    seq=i + 1,
                    blind_id=f"test{i}",
                    stored_relpath=file.name,
                    original_filename=file.name,
                    sha256=hashlib.sha256(file.read_bytes()).hexdigest(),
                )
            )
        db.create_campaign(
            "sample", "Audit", "", load_default_taxonomy(), records, allow_overlap=True
        )
        sock = socket.socket()
        sock.bind(("127.0.0.1", 0))
        server = uvicorn.Server(
            uvicorn.Config(app, log_level="error", access_log=False)
        )
        t = threading.Thread(target=server.run, kwargs={"sockets": [sock]}, daemon=True)
        t.start()
        try:
            for i in range(100):
                if server.started:
                    break
                time.sleep(0.05)
            subprocess.run(
                [
                    "node",
                    "tests/browser.cjs",
                    f"http://127.0.0.1:{sock.getsockname()[1]}",
                ],
                timeout=90,
                check=True,
            )
        finally:
            server.should_exit = True
            t.join(timeout=3)


if __name__ == "__main__":
    run()
