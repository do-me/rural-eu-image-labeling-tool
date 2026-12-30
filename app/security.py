"""Admin authentication, signed session cookies, fail-closed CSRF checks, and login rate limiting."""

from __future__ import annotations

import base64
import hashlib
import hmac
import threading
import time
from collections import OrderedDict
from urllib.parse import urlparse

from fastapi import HTTPException, Request, Response

ADMIN_COOKIE_NAME = "rl_admin_session"
SESSION_TTL_SECONDS = 12 * 3600
LOGIN_WINDOW_SECONDS = 300
MAX_FAILED_LOGINS = 10
MAX_TRACKED_CLIENTS = 10_000


class LoginRateLimiter:
    """In-memory per-client sliding-window failed-auth throttle with periodic pruning."""

    def __init__(
        self,
        max_attempts: int = MAX_FAILED_LOGINS,
        window_seconds: int = LOGIN_WINDOW_SECONDS,
    ) -> None:
        self._max_attempts = max_attempts
        self._window = window_seconds
        self._failures: OrderedDict[str, list[float]] = OrderedDict()
        self._last_sweep = time.monotonic()
        self._lock = threading.Lock()

    def _evict_if_over_cap(self, target_size: int) -> None:
        if len(self._failures) <= target_size:
            return
        # Prefer evicting oldest non-locked keys so actively throttled clients stay blocked.
        for key in list(self._failures.keys()):
            if len(self._failures) <= target_size:
                return
            if len(self._failures[key]) < self._max_attempts:
                self._failures.pop(key, None)
        while len(self._failures) > target_size:
            self._failures.popitem(last=False)

    def _sweep_if_needed(self, now: float, *, adding_new: bool = False) -> None:
        limit = MAX_TRACKED_CLIENTS - 1 if adding_new else MAX_TRACKED_CLIENTS
        over_cap = len(self._failures) > limit
        if not over_cap and (now - self._last_sweep) < self._window:
            return
        if over_cap and (now - self._last_sweep) < 5.0:
            self._evict_if_over_cap(limit)
            return
        stale = [
            key
            for key, times in self._failures.items()
            if not any(now - t < self._window for t in times)
        ]
        for key in stale:
            self._failures.pop(key, None)
        self._evict_if_over_cap(limit)
        self._last_sweep = now

    def check_allowed(self, client_key: str) -> None:
        now = time.monotonic()
        with self._lock:
            self._sweep_if_needed(now)
            recent = [
                t for t in self._failures.get(client_key, []) if now - t < self._window
            ]
            if recent:
                self._failures[client_key] = recent
            else:
                self._failures.pop(client_key, None)
            if len(recent) >= self._max_attempts:
                raise HTTPException(
                    status_code=429,
                    detail="Too many failed authentication attempts. Try again in a few minutes.",
                )

    def record_failure(self, client_key: str) -> None:
        now = time.monotonic()
        with self._lock:
            existing = self._failures.get(client_key)
            if existing is None:
                self._sweep_if_needed(now, adding_new=True)
                self._failures[client_key] = [now]
            else:
                recent = [t for t in existing if now - t < self._window]
                recent.append(now)
                self._failures[client_key] = recent
                self._failures.move_to_end(client_key)

    def clear(self, client_key: str) -> None:
        with self._lock:
            self._failures.pop(client_key, None)


def get_client_ip(request: Request, trusted_proxies: frozenset[str]) -> str:
    peer = request.client.host if request.client else "unknown"
    if trusted_proxies and peer in trusted_proxies:
        xff = ",".join(request.headers.getlist("X-Forwarded-For"))
        hops = [h.strip() for h in xff.split(",") if h.strip()]
        for hop in reversed(hops):
            if hop not in trusted_proxies:
                return hop
        if hops:
            return hops[0]
    return peer


def verify_admin_token(candidate: str, expected: str) -> bool:
    if not candidate or not expected:
        return False
    return hmac.compare_digest(candidate.encode("utf-8"), expected.encode("utf-8"))


def create_admin_cookie_value(
    secret: bytes, ttl_seconds: int = SESSION_TTL_SECONDS
) -> str:
    expires = int(time.time()) + ttl_seconds
    payload = f"admin:{expires}".encode("utf-8")
    sig = hmac.new(secret, payload, hashlib.sha256).digest()
    raw = payload + b"." + base64.urlsafe_b64encode(sig)
    return base64.urlsafe_b64encode(raw).decode("ascii")


def verify_admin_cookie_value(cookie_val: str | None, secret: bytes) -> bool:
    if not cookie_val:
        return False
    try:
        decoded = base64.urlsafe_b64decode(cookie_val.encode("ascii"))
        payload, sig_b64 = decoded.rsplit(b".", 1)
        expected_sig = hmac.new(secret, payload, hashlib.sha256).digest()
        provided_sig = base64.urlsafe_b64decode(sig_b64)
        if not hmac.compare_digest(provided_sig, expected_sig):
            return False
        role, exp_str = payload.decode("utf-8").split(":", 1)
        return role == "admin" and int(exp_str) > int(time.time())
    except Exception:
        return False


def set_admin_cookie(response: Response, secret: bytes, secure: bool) -> None:
    response.set_cookie(
        key=ADMIN_COOKIE_NAME,
        value=create_admin_cookie_value(secret),
        max_age=SESSION_TTL_SECONDS,
        httponly=True,
        samesite="strict",
        secure=secure,
        path="/",
    )


def clear_admin_cookie(response: Response, secure: bool) -> None:
    response.delete_cookie(
        key=ADMIN_COOKIE_NAME,
        path="/",
        httponly=True,
        samesite="strict",
        secure=secure,
    )


def authenticate_admin_request(
    request: Request,
    admin_token: str,
    session_secret: bytes,
    rate_limiter: LoginRateLimiter,
    trusted_proxies: frozenset[str],
) -> tuple[bool, bool]:
    """Return (authenticated, used_cookie). Rate-limits failed X-Admin-Token attempts."""
    header_token = request.headers.get("X-Admin-Token", "").strip()
    if header_token:
        client_ip = get_client_ip(request, trusted_proxies)
        rate_limiter.check_allowed(client_ip)
        if verify_admin_token(header_token, admin_token):
            rate_limiter.clear(client_ip)
            return True, False
        rate_limiter.record_failure(client_ip)
        return False, False
    cookie_ok = verify_admin_cookie_value(
        request.cookies.get(ADMIN_COOKIE_NAME), session_secret
    )
    return cookie_ok, cookie_ok


def _normalize_host_port(netloc: str, scheme: str) -> str:
    clean = netloc.strip().lower()
    if not clean:
        return ""
    if scheme == "https" and clean.endswith(":443"):
        return clean[:-4]
    if scheme == "http" and clean.endswith(":80"):
        return clean[:-3]
    return clean


def _expected_request_host(request: Request, trusted_proxies: frozenset[str]) -> str:
    peer = request.client.host if request.client else ""
    if trusted_proxies and peer in trusted_proxies:
        xfh = ",".join(request.headers.getlist("X-Forwarded-Host"))
        hops = [h.strip() for h in xfh.split(",") if h.strip()]
        if hops:
            return hops[-1]
    return request.headers.get("Host", "").strip()


def enforce_same_origin_for_cookie_mutation(
    request: Request,
    trusted_proxies: frozenset[str] = frozenset(),
    secure_cookies: bool = False,
    require_header: bool = False,
    check_admin_cookie: bool = True,
) -> None:
    """Fail-closed same-origin verification for cookie-authenticated mutations."""
    fetch_site = request.headers.get("Sec-Fetch-Site", "").strip().lower()
    if fetch_site and fetch_site not in ("same-origin", "none"):
        raise HTTPException(status_code=403, detail="Cross-site request rejected.")

    origin = request.headers.get("Origin", "").strip()
    referer = request.headers.get("Referer", "").strip()
    source = origin or referer
    if not source:
        if require_header or (
            check_admin_cookie and request.cookies.get(ADMIN_COOKIE_NAME)
        ):
            raise HTTPException(
                status_code=403, detail="Missing Origin or Referer header."
            )
        return

    parsed = urlparse(source)
    scheme = (parsed.scheme or "").lower()
    if secure_cookies and scheme != "https":
        raise HTTPException(status_code=403, detail="Cross-origin request rejected.")

    expected_raw = _expected_request_host(request, trusted_proxies)
    actual_host = _normalize_host_port(parsed.netloc, scheme)
    expected_host = _normalize_host_port(expected_raw, scheme)
    if not actual_host or not expected_host or actual_host != expected_host:
        raise HTTPException(status_code=403, detail="Cross-origin request rejected.")
