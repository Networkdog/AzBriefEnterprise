"""Shared browser authentication (Microsoft Entra Easy Auth + built-in KT ID/Password).

Supports two modes controlled by ``AUTH_PROVIDER``:

* ``entra`` (default): App Service built-in authentication validates the Entra ID token
  before a request reaches Python and injects ``X-MS-CLIENT-PRINCIPAL*`` headers.
* ``password``: Single-instance built-in operator sign-in using a salted OWASP ``scrypt``
  verifier (or Key Vault secret reference, guarded fail-closed if ``@Microsoft.KeyVault(...)``
  is still unresolved) and an opaque server-side session cookie.
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import hmac
import json
import os
import secrets
import threading
import time
from dataclasses import dataclass, field
from typing import Callable, Optional
from urllib.parse import quote, urlparse

from fastapi import HTTPException, Request

PRINCIPAL_HEADER = "X-MS-CLIENT-PRINCIPAL"
PRINCIPAL_ID_HEADER = "X-MS-CLIENT-PRINCIPAL-ID"
PRINCIPAL_NAME_HEADER = "X-MS-CLIENT-PRINCIPAL-NAME"

SESSION_COOKIE_SECURE = "__Host-azbrief-session"
SESSION_COOKIE_PLAIN = "azbrief-session"
_SCRYPT_PARAMS = (32768, 8, 3)  # OWASP memory-hard profile (~32 MiB, p=3)
_SCRYPT_MAX_N, _SCRYPT_MAX_R, _SCRYPT_MAX_P = 131072, 16, 8
_PBKDF2_DEFAULT_ITERATIONS = 600_000
_PBKDF2_MIN_ITERATIONS, _PBKDF2_MAX_ITERATIONS = 100_000, 2_000_000
_IDLE_TIMEOUT_SECONDS = 1800
_MAX_ACTIVE_SESSIONS = 32
_MAX_LOGIN_FAILURES = 5
_LOCKOUT_SECONDS = 300

_NAME_CLAIMS = (
    "preferred_username",
    "upn",
    "email",
    "http://schemas.xmlsoap.org/ws/2005/05/identity/claims/emailaddress",
    "http://schemas.xmlsoap.org/ws/2005/05/identity/claims/name",
    "name",
)
_ID_CLAIMS = (
    "oid",
    "http://schemas.microsoft.com/identity/claims/objectidentifier",
    "sub",
)


def is_unresolved_keyvault_reference(value: Optional[str]) -> bool:
    """Return True when an App Service Key Vault reference has not been resolved yet."""
    return bool(value and value.strip().casefold().startswith("@microsoft.keyvault("))


def _b64url_encode(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


def _b64url_decode(encoded: str) -> bytes:
    return base64.urlsafe_b64decode(encoded + "=" * (-len(encoded) % 4))


def hash_password_scrypt(password: str) -> str:
    """Create a salted ``scrypt:N:r:p:salt:digest`` verifier safe for app settings."""
    if len(password) < 8:
        raise ValueError("Password must be at least 8 characters.")
    salt = secrets.token_bytes(16)
    n, r, p = _SCRYPT_PARAMS
    digest = hashlib.scrypt(
        password.encode("utf-8"),
        salt=salt,
        n=n,
        r=r,
        p=p,
        maxmem=256 * 1024 * 1024,
        dklen=32,
    )
    return f"scrypt:{n}:{r}:{p}:{_b64url_encode(salt)}:{_b64url_encode(digest)}"


def _parse_scrypt_hash(encoded: str) -> tuple[int, int, int, bytes, bytes]:
    parts = encoded.strip().split(":")
    if len(parts) != 6 or parts[0] != "scrypt":
        raise ValueError("Invalid scrypt password verifier format.")
    n, r, p = (int(item) for item in parts[1:4])
    salt = _b64url_decode(parts[4])
    digest = _b64url_decode(parts[5])
    if (
        n < 16384
        or n & (n - 1)
        or n > _SCRYPT_MAX_N
        or not (1 <= r <= _SCRYPT_MAX_R)
        or not (1 <= p <= _SCRYPT_MAX_P)
        or len(salt) < 16
        or len(digest) < 32
    ):
        raise ValueError("scrypt parameters out of allowed bounds.")
    return n, r, p, salt, digest


def verify_password_scrypt(password: str, encoded_hash: str) -> bool:
    """Verify ``password`` against a ``scrypt:N:r:p:salt:digest`` verifier in constant time."""
    n, r, p, salt, expected_digest = _parse_scrypt_hash(encoded_hash)
    candidate_digest = hashlib.scrypt(
        password.encode("utf-8"),
        salt=salt,
        n=n,
        r=r,
        p=p,
        maxmem=256 * 1024 * 1024,
        dklen=len(expected_digest),
    )
    return hmac.compare_digest(candidate_digest, expected_digest)


def hash_password_pbkdf2(password: str, iterations: int = _PBKDF2_DEFAULT_ITERATIONS) -> str:
    """Create a salted ``pbkdf2_sha256:iterations:salt_hex:dk_hex`` verifier."""
    if len(password) < 8:
        raise ValueError("Password must be at least 8 characters.")
    if not (_PBKDF2_MIN_ITERATIONS <= iterations <= _PBKDF2_MAX_ITERATIONS):
        raise ValueError("PBKDF2 iterations out of allowed bounds.")
    salt = secrets.token_bytes(16)
    dk = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, iterations, dklen=32)
    return f"pbkdf2_sha256:{iterations}:{salt.hex()}:{dk.hex()}"


def _parse_pbkdf2_hash(encoded: str) -> tuple[int, bytes, bytes]:
    parts = encoded.strip().split(":")
    if len(parts) != 4 or parts[0] != "pbkdf2_sha256":
        raise ValueError("Invalid PBKDF2 password verifier format.")
    iterations = int(parts[1])
    try:
        salt = binascii.unhexlify(parts[2])
        digest = binascii.unhexlify(parts[3])
    except (binascii.Error, ValueError) as exc:
        raise ValueError("Invalid PBKDF2 hex encoding.") from exc
    if (
        not (_PBKDF2_MIN_ITERATIONS <= iterations <= _PBKDF2_MAX_ITERATIONS)
        or len(salt) < 16
        or len(digest) < 32
    ):
        raise ValueError("PBKDF2 parameters out of allowed bounds.")
    return iterations, salt, digest


def is_password_hash(value: str) -> bool:
    """Return True when ``value`` is a supported ``scrypt:`` or ``pbkdf2_sha256:`` verifier."""
    normalized = value.strip()
    return normalized.startswith("scrypt:") or normalized.startswith("pbkdf2_sha256:")


def validate_password_hash(encoded_hash: str) -> None:
    """Validate that ``encoded_hash`` is a well-formed ``scrypt`` or ``pbkdf2_sha256`` verifier."""
    normalized = encoded_hash.strip()
    if normalized.startswith("scrypt:"):
        _parse_scrypt_hash(normalized)
        return
    if normalized.startswith("pbkdf2_sha256:"):
        _parse_pbkdf2_hash(normalized)
        return
    raise ValueError("Unsupported password verifier format.")


def verify_password_hash(password: str, encoded_hash: str) -> bool:
    """Verify ``password`` against either a ``pbkdf2_sha256`` or ``scrypt`` verifier."""
    normalized = encoded_hash.strip()
    if normalized.startswith("scrypt:"):
        return verify_password_scrypt(password, normalized)
    if normalized.startswith("pbkdf2_sha256:"):
        iterations, salt, expected_digest = _parse_pbkdf2_hash(normalized)
        candidate_digest = hashlib.pbkdf2_hmac(
            "sha256",
            password.encode("utf-8"),
            salt,
            iterations,
            dklen=len(expected_digest),
        )
        return hmac.compare_digest(candidate_digest, expected_digest)
    raise ValueError("Unsupported password verifier format.")


@dataclass
class EasyAuthPrincipal:
    """Authenticated caller resolved from App Service Easy Auth or built-in session."""

    id: str = ""
    name: str = ""
    groups: list[str] = field(default_factory=list)
    auth_mode: str = "entra"

    @property
    def identifiers(self) -> set[str]:
        """Lowercased values matched against principal allow-lists."""
        values = {self.id, self.name, *self.groups}
        return {v.lower() for v in values if v}

    @property
    def display(self) -> str:
        return self.name or self.id or "unknown"


# Backwards-compatible alias retained for existing Admin/Archive route type annotations.
AdminPrincipal = EasyAuthPrincipal


@dataclass
class _FailureWindow:
    timestamps: list[float] = field(default_factory=list)


class PasswordSessionManager:
    """Thread-safe in-memory session & brute-force throttle for built-in password mode."""

    def __init__(self, clock: Callable[[], float] = time.monotonic) -> None:
        self._clock = clock
        self._lock = threading.Lock()
        self._verify_lock = threading.Lock()
        self._sessions: dict[str, tuple[str, str, float, float]] = {}
        self._failures: dict[str, _FailureWindow] = {}

    def clear(self) -> None:
        with self._lock:
            self._sessions.clear()
            self._failures.clear()

    @staticmethod
    def _credential_fingerprint(username: str, secret_material: str) -> str:
        return hashlib.sha256(f"{username}\0{secret_material}".encode("utf-8")).hexdigest()

    @staticmethod
    def _resolve_verifier(settings) -> tuple[str, str, str]:
        """Return ``(username, mode, verifier)`` or raise 503 when unresolved/unconfigured."""
        username = (getattr(settings, "admin_username", "") or "admin").strip()
        raw_pw = (getattr(settings, "admin_password", None) or "").strip()
        raw_hash = (getattr(settings, "admin_password_hash", None) or "").strip()

        if is_unresolved_keyvault_reference(raw_pw) or (
            not raw_pw and is_unresolved_keyvault_reference(raw_hash)
        ):
            raise HTTPException(
                status_code=503,
                detail=(
                    "관리자 비밀번호 Key Vault 참조가 아직 확인되지 않았습니다. "
                    "User-Assigned Managed Identity에 Key Vault Secrets User 권한 부여 후 앱을 재시작하세요."
                ),
            )
        if raw_pw:
            if is_password_hash(raw_pw):
                try:
                    validate_password_hash(raw_pw)
                except ValueError as exc:
                    raise HTTPException(
                        status_code=503,
                        detail="ADMIN_PASSWORD 해시 설정 형식이 올바르지 않습니다.",
                    ) from exc
                return username, "hash", raw_pw
            return username, "plain", raw_pw
        if raw_hash:
            try:
                validate_password_hash(raw_hash)
            except ValueError as exc:
                raise HTTPException(
                    status_code=503,
                    detail="ADMIN_PASSWORD_HASH 설정 형식이 올바르지 않습니다.",
                ) from exc
            return username, "hash", raw_hash
        raise HTTPException(
            status_code=503,
            detail="관리자 비밀번호(ADMIN_PASSWORD 또는 ADMIN_PASSWORD_HASH)가 구성되지 않았습니다.",
        )

    def _expire_locked(self, now: float, absolute_seconds: int) -> None:
        for token_hash, (_, _, created, last_seen) in list(self._sessions.items()):
            if now - created > absolute_seconds or now - last_seen > _IDLE_TIMEOUT_SECONDS:
                self._sessions.pop(token_hash, None)

    def _check_throttle_locked(self, now: float, client_ip: str) -> None:
        if len(self._failures) > 512:
            for key, win in list(self._failures.items()):
                win.timestamps = [ts for ts in win.timestamps if now - ts < _LOCKOUT_SECONDS]
                if not win.timestamps:
                    self._failures.pop(key, None)
        win = self._failures.get(client_ip)
        if not win:
            return
        win.timestamps = [ts for ts in win.timestamps if now - ts < _LOCKOUT_SECONDS]
        if len(win.timestamps) >= _MAX_LOGIN_FAILURES:
            retry_after = max(1, int(_LOCKOUT_SECONDS - (now - win.timestamps[0])) + 1)
            raise HTTPException(
                status_code=429,
                detail="로그인 시도가 너무 많습니다. 잠시 후 다시 시도해 주세요.",
                headers={"Retry-After": str(retry_after)},
            )

    def login(self, settings, username: str, password: str, client_ip: str) -> str:
        expected_user, mode, verifier = self._resolve_verifier(settings)
        fingerprint = self._credential_fingerprint(expected_user, verifier)
        absolute_seconds = int(getattr(settings, "auth_session_hours", 8)) * 3600

        with self._verify_lock:
            now = self._clock()
            with self._lock:
                self._check_throttle_locked(now, client_ip)

            user_ok = hmac.compare_digest(
                hashlib.sha256(username.encode("utf-8")).digest(),
                hashlib.sha256(expected_user.encode("utf-8")).digest(),
            )
            if mode == "plain":
                pw_ok = hmac.compare_digest(
                    hashlib.sha256(password.encode("utf-8")).digest(),
                    hashlib.sha256(verifier.encode("utf-8")).digest(),
                )
            else:
                pw_ok = verify_password_hash(password, verifier)

            now = self._clock()
            with self._lock:
                if not (user_ok and pw_ok):
                    self._failures.setdefault(client_ip, _FailureWindow()).timestamps.append(now)
                    raise HTTPException(
                        status_code=401,
                        detail="아이디 또는 비밀번호가 올바르지 않습니다.",
                    )
                self._failures.pop(client_ip, None)
                self._expire_locked(now, absolute_seconds)
                while len(self._sessions) >= _MAX_ACTIVE_SESSIONS:
                    oldest_key = min(self._sessions, key=lambda k: self._sessions[k][3])
                    self._sessions.pop(oldest_key, None)
                token = secrets.token_urlsafe(32)
                token_hash = hashlib.sha256(token.encode("ascii")).hexdigest()
                self._sessions[token_hash] = (expected_user, fingerprint, now, now)
                return token

    def authenticate(self, settings, token: str) -> Optional[EasyAuthPrincipal]:
        if not token:
            return None
        try:
            expected_user, _, verifier = self._resolve_verifier(settings)
        except HTTPException:
            return None
        fingerprint = self._credential_fingerprint(expected_user, verifier)
        absolute_seconds = int(getattr(settings, "auth_session_hours", 8)) * 3600
        token_hash = hashlib.sha256(token.encode("utf-8", errors="ignore")).hexdigest()
        now = self._clock()
        with self._lock:
            self._expire_locked(now, absolute_seconds)
            record = self._sessions.get(token_hash)
            if record is None:
                return None
            stored_user, stored_fp, created, _ = record
            if not hmac.compare_digest(stored_fp, fingerprint):
                self._sessions.pop(token_hash, None)
                return None
            self._sessions[token_hash] = (stored_user, stored_fp, created, now)
            return EasyAuthPrincipal(
                id=f"local:{stored_user}",
                name=stored_user,
                auth_mode="password",
            )

    def logout(self, token: Optional[str]) -> None:
        if not token:
            return
        token_hash = hashlib.sha256(token.encode("utf-8", errors="ignore")).hexdigest()
        with self._lock:
            self._sessions.pop(token_hash, None)


password_session_manager = PasswordSessionManager()


def is_https_request(request: Request) -> bool:
    forwarded_proto = request.headers.get("X-Forwarded-Proto", "").split(",")[0].strip().lower()
    return forwarded_proto == "https" or request.url.scheme == "https"


def session_cookie_name(request: Request) -> str:
    return SESSION_COOKIE_SECURE if is_https_request(request) else SESSION_COOKIE_PLAIN


def extract_session_token(request: Request) -> str:
    cookie_token = (
        request.cookies.get(SESSION_COOKIE_SECURE)
        or request.cookies.get(SESSION_COOKIE_PLAIN)
        or ""
    ).strip()
    if cookie_token:
        return cookie_token
    auth_header = request.headers.get("Authorization", "")
    if auth_header.startswith("Bearer "):
        return auth_header[7:].strip()
    return ""


def enforce_same_origin_mutation(request: Request) -> None:
    """Reject cross-site state-changing requests when cookie sessions are active."""
    if request.method.upper() in {"GET", "HEAD", "OPTIONS"}:
        return
    sec_fetch_site = request.headers.get("Sec-Fetch-Site", "").strip().lower()
    if sec_fetch_site == "cross-site":
        raise HTTPException(status_code=403, detail="Cross-site request blocked.")
    origin = request.headers.get("Origin", "").strip()
    if origin:
        parsed = urlparse(origin)
        req_host = (
            request.headers.get("X-Forwarded-Host")
            or request.headers.get("Host")
            or request.url.netloc
        )
        req_host_primary = req_host.split(",")[0].strip().casefold()
        if not parsed.netloc or parsed.netloc.casefold() != req_host_primary:
            raise HTTPException(status_code=403, detail="Cross-origin request blocked.")


def sanitize_next_path(raw_next: Optional[str], default: str = "/admin") -> str:
    """Allow only local relative paths starting with a single ``/``."""
    candidate = (raw_next or "").strip()
    if (
        not candidate
        or not candidate.startswith("/")
        or candidate.startswith("//")
        or "\\" in candidate
    ):
        return default
    parsed = urlparse(candidate)
    if parsed.scheme or parsed.netloc:
        return default
    return candidate


def sign_in_redirect_url(next_path: str = "/admin", auth_provider: str = "entra") -> str:
    safe_next = sanitize_next_path(next_path)
    if auth_provider == "password":
        return f"/login?next={quote(safe_next, safe='/')}"
    return f"/.auth/login/aad?post_login_redirect_uri={quote(safe_next, safe='/')}"


def _active_settings():
    try:
        from src.config import get_settings

        return get_settings()
    except Exception:
        return None


def _active_auth_provider() -> tuple[str, object]:
    settings = _active_settings()
    if settings is not None:
        return getattr(settings, "auth_provider", "entra"), settings
    raw = os.environ.get("AUTH_PROVIDER", "entra").strip().lower()
    return ("password" if raw == "password" else "entra"), None


def _decode_principal_header(raw: str) -> tuple[str, str, list[str]]:
    """Decode the base64 EasyAuth principal JSON into ``(id, name, groups)``."""
    try:
        padded = raw + "=" * (-len(raw) % 4)
        payload = json.loads(base64.b64decode(padded).decode("utf-8"))
    except (binascii.Error, ValueError, UnicodeDecodeError):
        return "", "", []

    claims = payload.get("claims") or []
    by_type: dict[str, list[str]] = {}
    for claim in claims:
        if not isinstance(claim, dict):
            continue
        claim_type = str(claim.get("typ", ""))
        claim_value = str(claim.get("val", ""))
        if claim_type and claim_value:
            by_type.setdefault(claim_type, []).append(claim_value)

    def first(candidates: tuple[str, ...]) -> str:
        for key in candidates:
            values = by_type.get(key)
            if values:
                return values[0]
        return ""

    return first(_ID_CLAIMS), first(_NAME_CLAIMS), by_type.get("groups", [])


def extract_principal(request: Request) -> Optional[EasyAuthPrincipal]:
    """Extract an authenticated principal from Easy Auth headers or password session."""
    provider, settings = _active_auth_provider()
    if provider == "password" and settings is not None:
        token = extract_session_token(request)
        return password_session_manager.authenticate(settings, token)

    principal_id = request.headers.get(PRINCIPAL_ID_HEADER, "").strip()
    principal_name = request.headers.get(PRINCIPAL_NAME_HEADER, "").strip()
    groups: list[str] = []

    raw = request.headers.get(PRINCIPAL_HEADER)
    if raw:
        claim_id, claim_name, claim_groups = _decode_principal_header(raw)
        principal_id = principal_id or claim_id
        principal_name = principal_name or claim_name
        groups = claim_groups

    if not principal_id and not principal_name:
        return None
    return EasyAuthPrincipal(id=principal_id, name=principal_name, groups=groups, auth_mode="entra")
