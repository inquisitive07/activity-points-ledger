"""Password hashing (bcrypt) and access tokens (HS256 JWT, subject = login email).

A token only says who the caller is. Role, account status and associations are re-read from user_account on every
request (app/deps.py), so a disabled account or a logged-out token stops working immediately.
"""
import hashlib
import hmac
import secrets
import uuid
from datetime import datetime, timedelta, timezone

import bcrypt
import jwt

from app.config import settings

ALGORITHM = "HS256"
REQUIRED_CLAIMS = ["sub", "iat", "exp", "jti", "pwd"]
MIN_PASSWORD_CHARS = 10
MAX_PASSWORD_BYTES = 72                       # bcrypt ignores everything after this
_LETTERS = "abcdefghjkmnpqrstuvwxyz23456789"  # no 0/o, 1/l/i: first passwords are read from paper and typed


def hash_password(plain: str) -> str:
    return bcrypt.hashpw(plain.encode(), bcrypt.gensalt()).decode()


def temporary_password() -> tuple[str, str]:
    """(a random first password such as "k7mq-x2vp-9htc", its hash). About 59 random bits, so it cannot be guessed even
    from a leaked hash; the lower bcrypt cost only makes 1,500 logins at once take seconds instead of minutes. A password
    a person chooses is always hashed by hash_password()."""
    plain = "-".join("".join(secrets.choice(_LETTERS) for _ in range(4)) for _ in range(3))
    return plain, bcrypt.hashpw(plain.encode(), bcrypt.gensalt(rounds=8)).decode()


def password_problem(new: str, *about: str | None) -> str:
    """Why a chosen password is refused, or "". `about`: the account's own email and IDs."""
    if len(new) < MIN_PASSWORD_CHARS:
        return f"Use at least {MIN_PASSWORD_CHARS} characters"
    if len(new.encode()) > MAX_PASSWORD_BYTES:
        return f"Use at most {MAX_PASSWORD_BYTES} characters"
    if len(set(new)) < 5:
        return "Use more different characters"
    if any(a and len(a) >= 5 and a.lower() in new.lower() for a in about):
        return "Do not use your email, USN or admission number in the password"
    return ""


def fingerprint(password_hash: str) -> str:
    """Ties a token to the password it was issued for: after a change or reset, older tokens stop working at once.
    Keyed, so a token says nothing about the hash."""
    return hmac.new(settings.jwt_secret.encode(), password_hash.encode(), hashlib.sha256).hexdigest()[:24]


def verify_password(plain: str, hashed: str) -> bool:
    try:
        return bcrypt.checkpw(plain.encode(), hashed.encode())
    except ValueError:          # malformed stored hash, or a password bcrypt refuses: never a match
        return False


def create_token(email: str, role: str, password_hash: str, *, must_change: bool = False) -> tuple[str, int]:
    """Return (token, lifetime in seconds). `role` is informational for the client; the server never trusts it.
    `must_change` marks a session opened with a first password: it can only choose a new one (app/deps.py)."""
    lifetime = settings.access_token_minutes * 60
    now = datetime.now(timezone.utc)
    claims = {"sub": email, "role": role, "iat": now, "exp": now + timedelta(seconds=lifetime),
              "jti": uuid.uuid4().hex, "pwd": fingerprint(password_hash)}
    if must_change:
        claims["must_change"] = True
    return jwt.encode(claims, settings.jwt_secret, algorithm=ALGORITHM), lifetime


def decode_token(token: str) -> dict:
    """Verify signature, algorithm and expiry, and require the claims the API relies on. Raises jwt.PyJWTError."""
    return jwt.decode(token, settings.jwt_secret, algorithms=[ALGORITHM], options={"require": REQUIRED_CLAIMS})
