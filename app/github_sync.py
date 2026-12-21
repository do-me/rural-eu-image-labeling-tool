"""Append verified label batches to a dedicated private GitHub repository."""

import base64
import hashlib
import http.client
import json
import logging
import os
import re
import threading
from itertools import islice

from app.history import HistoryError
from app.recovery import event_record, event_watermark

logger = logging.getLogger(__name__)
BATCH = re.compile(r"results/(\d{12})-(\d{12})\.jsonl")


def records(conn, after_event_id: int = 0):
    sql = """SELECT e.*,ci.public_id,ci.sha256 AS original_sha256,ci.media_sha256
           FROM annotation_events e LEFT JOIN campaign_images ci ON ci.id=e.image_id
           WHERE e.event_id > ?
           ORDER BY e.event_id"""
    for expected, row in enumerate(
        conn.execute(sql, (after_event_id,)), after_event_id + 1
    ):
        if row["event_id"] != expected or not row["public_id"]:
            raise HistoryError("Missing event or image in label history")
        yield (
            json.dumps(
                event_record(row),
                sort_keys=True,
                ensure_ascii=False,
                separators=(",", ":"),
            )
            + "\n"
        ).encode()


def blob_id(data):
    # Git's object identifier for an exact byte sequence.
    return hashlib.sha1(
        f"blob {len(data)}\0".encode() + data, usedforsecurity=False
    ).hexdigest()


def verify_prefix(tree, conn, cached_batches=None):
    if tree["truncated"]:
        raise HistoryError("Incomplete GitHub tree")
    result_items = []
    for item in sorted(tree["tree"], key=lambda entry: entry["path"]):
        path = item["path"]
        if not path.startswith("results/"):
            continue
        match = BATCH.fullmatch(path)
        if not match or item["mode"] != "100644":
            raise HistoryError("Unexpected GitHub results entry")
        start, end = map(int, match.groups())
        result_items.append((path, start, end, item["sha"]))

    last = 0
    stream = None
    stream_pos = 0
    for path, start, end, remote_sha in result_items:
        if start != last + 1 or not 1 <= end - last <= 100:
            raise HistoryError("Discontinuous GitHub results")
        if cached_batches is not None and cached_batches.get(path) == (
            start,
            end,
            remote_sha,
        ):
            last = end
            continue
        if stream is None or stream_pos != last:
            stream = records(conn, after_event_id=last)
            stream_pos = last
        rows = list(islice(stream, end - last))
        stream_pos += len(rows)
        if len(rows) != end - last or blob_id(b"".join(rows)) != remote_sha:
            raise HistoryError("GitHub results ahead of or inconsistent with SQLite")
        if cached_batches is not None:
            cached_batches[path] = (start, end, remote_sha)
        last = end

    if cached_batches is not None:
        remote_paths = {path for path, _, _, _ in result_items}
        for stale in list(cached_batches):
            if stale not in remote_paths:
                raise HistoryError("Previously verified GitHub results are missing")
    return last


class GithubSync:
    def __init__(self):
        self.repo = os.getenv("LABELER_GITHUB_REPO", "").strip()
        self.token = os.getenv("LABELER_GITHUB_TOKEN", "").strip()
        self.repo_id = os.getenv("LABELER_GITHUB_REPO_ID", "").strip()
        self.mode = os.getenv("LABELER_GITHUB_MODE", "").strip() or (
            "strict" if self.repo else "off"
        )
        self.lock = threading.Lock()
        self.verified = 0
        self.failed = False
        self._verified_batches: dict[str, tuple[int, int, str]] = {}
        if self.mode == "off" and not any((self.token, self.repo, self.repo_id)):
            return
        if (
            self.mode not in {"strict", "background"}
            or not self.token
            or not self.repo_id.isdecimal()
            or not re.fullmatch(r"[a-zA-Z0-9-]+/[a-zA-Z0-9_.-]+", self.repo)
            or self.repo.split("/")[1] in (".", "..")
        ):
            raise ValueError(
                "Configure GitHub repo, numeric repo ID, token and strict or background mode together"
            )

    def request(self, path, body=None):
        client = http.client.HTTPSConnection("api.github.com", timeout=12)
        headers = {
            "Authorization": "Bearer " + self.token,
            "User-Agent": "rural-labeler",
            "Content-Type": "application/json",
            "Cache-Control": "no-cache",
        }
        try:
            client.request(
                "PUT" if body else "GET",
                "/repos/" + self.repo + path,
                json.dumps(body).encode() if body else None,
                headers,
            )
            response = client.getresponse()
            if response.status not in (200, 201):
                raise OSError(f"GitHub sync HTTP {response.status}")
            return json.loads(response.read())
        finally:
            client.close()

    def check_private(self):
        repo = self.request("")
        if (
            repo["private"] is not True
            or repo["visibility"] != "private"
            or str(repo["id"]) != self.repo_id
        ):
            raise HistoryError(
                "Refusing unrecognized or non-private GitHub destination"
            )

    def upload(self, stream, last):
        while batch := list(islice(stream, 100)):
            end = last + len(batch)
            path = f"/contents/results/{last + 1:012}-{end:012}.jsonl"
            data = b"".join(batch)
            self.check_private()
            self.request(
                path,
                {
                    "branch": "main",
                    "message": f"Store label events {last + 1} through {end}",
                    "content": base64.b64encode(data).decode(),
                },
            )
            last = end
        return last

    def sync(self, db):
        if self.mode == "off":
            return
        with self.lock, db._github_lock, db.read_conn() as conn:
            conn.execute("BEGIN")
            try:
                self.check_private()
                tree = "/git/trees/main?recursive=1"
                remote = verify_prefix(self.request(tree), conn, self._verified_batches)
                if remote < self.verified:
                    raise HistoryError("Previously verified GitHub results are missing")
                target = event_watermark(conn)
                if remote < target:
                    self.upload(records(conn, after_event_id=remote), remote)
                    remote = verify_prefix(
                        self.request(tree), conn, self._verified_batches
                    )
                if remote != target:
                    raise OSError("GitHub upload has not been verified")
                self.verified = remote
                self.failed = False
            except HistoryError:
                self.failed = True
                db.quarantined = True
                raise
            except (
                OSError,
                http.client.HTTPException,
                ValueError,
                KeyError,
                TypeError,
            ) as exc:
                self.failed = True
                logger.warning("GitHub result sync pending (%s)", type(exc).__name__)
                if self.mode == "strict":
                    raise OSError("GitHub results pending verification") from exc
