"""Password-protected participant names and session-scoped browser grants."""

from __future__ import annotations

import hashlib
import hmac
import secrets
import time

from fastapi import HTTPException, Request, Response

from app.config import Settings
from app.db import Database
from app.db_schema import normalize_labeler_name
from app.security import SESSION_TTL_SECONDS, LoginRateLimiter, get_client_ip

COOKIE = "rl_participant"
ROUNDS = 600_000


def password_record(password: str, salt: str | None = None) -> str:
    if len(password) < 4:
        raise ValueError("Use at least four characters.")
    salt = salt or secrets.token_hex(16)
    digest = hashlib.pbkdf2_hmac(
        "sha256", password.encode(), bytes.fromhex(salt), ROUNDS
    )
    return f"{salt}.{digest.hex()}"


class Participants:
    def __init__(self, db: Database, cfg: Settings):
        self.db = db
        self.cfg = cfg
        self.limiter = LoginRateLimiter()

    def authenticate(
        self, request: Request, name: str, password: str, register: bool
    ) -> str:
        key, _ = normalize_labeler_name(name)
        client = get_client_ip(request, self.cfg.trusted_proxies)
        throttle = f"{client}:{key}"
        self.limiter.check_allowed(throttle)
        with self.db.read_conn() as conn:
            record = conn.execute(
                "SELECT credential FROM participants WHERE labeler_key=?", (key,)
            ).fetchone()
        if record is None:
            if not register:
                return ""
            encoded = password_record(password)
            with self.db.write_tx() as conn:
                conn.execute(
                    "INSERT OR IGNORE INTO participants VALUES (?,?)", (key, encoded)
                )
                record = conn.execute(
                    "SELECT credential FROM participants WHERE labeler_key=?", (key,)
                ).fetchone()
                if record[0] == encoded:
                    return encoded
        stored = record[0]
        if stored is None:
            raise HTTPException(
                403, "Ask the administrator to set a password for this existing name."
            )
        if not hmac.compare_digest(
            stored, password_record(password, stored.split(".")[0])
        ):
            self.limiter.record_failure(throttle)
            raise HTTPException(
                401,
                "Incorrect password for this name. New labelers should choose a distinct name.",
            )
        self.limiter.clear(throttle)
        return stored

    def _signature(self, sid: str, expiry: str, credential: str) -> str:
        message = f"participant:{sid}:{expiry}:{credential}".encode()
        return hmac.digest(self.cfg.session_secret, message, "sha256").hex()

    def grant(self, response: Response, sid: str, credential: str) -> None:
        expiry = str(int(time.time()) + SESSION_TTL_SECONDS)
        signature = self._signature(sid, expiry, credential)
        response.set_cookie(
            COOKIE,
            f"{sid}.{expiry}.{signature}",
            httponly=True,
            secure=self.cfg.secure_cookies,
            samesite="strict",
            path="/api",
            max_age=SESSION_TTL_SECONDS,
        )

    def require(self, request: Request, session_id: str | None = None) -> str:
        value = request.cookies.get(COOKIE, "")
        sid, _, tail = value.partition(".")
        expiry, _, signature = tail.partition(".")
        denied = HTTPException(401, "Sign in again to continue this session.")
        if (
            (session_id is not None and sid != session_id)
            or not expiry.isascii()
            or not expiry.isdigit()
            or len(expiry) > 12
            or int(expiry) <= time.time()
        ):
            raise denied
        with self.db.read_conn() as conn:
            row = conn.execute(
                "SELECT credential FROM participants JOIN sessions USING (labeler_key) WHERE sessions.id=?",
                (sid,),
            ).fetchone()
        if (
            not row
            or not row[0]
            or not hmac.compare_digest(
                signature.encode(), self._signature(sid, expiry, row[0]).encode()
            )
        ):
            raise denied
        return sid
