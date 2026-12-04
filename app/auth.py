"""Simple password auth with session cookies."""
import hashlib
import hmac
import os
import secrets
from fastapi import Request, HTTPException, Depends
from starlette.responses import RedirectResponse
from .database import get_setting, set_setting

SESSION_COOKIE = "jobs_session"

def _get_session_secret():
    secret = get_setting("session_secret")
    if not secret:
        secret = secrets.token_hex(32)
        set_setting("session_secret", secret)
    return secret


def hash_password(pw: str) -> str:
    salt = secrets.token_hex(8)
    digest = hashlib.sha256(f"{salt}:{pw}".encode()).hexdigest()
    return f"{salt}${digest}"


def verify_password(pw: str, stored: str) -> bool:
    try:
        salt, digest = stored.split("$", 1)
    except ValueError:
        return False
    expected = hashlib.sha256(f"{salt}:{pw}".encode()).hexdigest()
    return hmac.compare_digest(digest, expected)


def make_token() -> str:
    secret = _get_session_secret()
    nonce = secrets.token_hex(16)
    sig = hmac.new(secret.encode(), nonce.encode(), hashlib.sha256).hexdigest()
    return f"{nonce}.{sig}"


def verify_token(token: str) -> bool:
    try:
        nonce, sig = token.split(".", 1)
    except ValueError:
        return False
    secret = _get_session_secret()
    expected = hmac.new(secret.encode(), nonce.encode(), hashlib.sha256).hexdigest()
    return hmac.compare_digest(sig, expected)


def require_login(request: Request):
    token = request.cookies.get(SESSION_COOKIE)
    if not token or not verify_token(token):
        # Redirect to /login (using RedirectResponse via exception)
        raise HTTPException(status_code=303, headers={"Location": "/login"})
    return True


def require_login_api(request: Request):
    """Same check for JSON endpoints: a 401 the page can act on, not a redirect."""
    token = request.cookies.get(SESSION_COOKIE)
    if not token or not verify_token(token):
        raise HTTPException(status_code=401, detail="Sign in required")
    return True
