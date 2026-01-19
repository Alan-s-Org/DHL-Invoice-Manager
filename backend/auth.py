"""Simple password-based authentication for the DHL Invoice Manager."""
import os
import secrets
import hashlib
import hmac
from datetime import datetime, timedelta
from typing import Optional
from functools import wraps

from fastapi import Request, HTTPException, Depends, Response
from fastapi.responses import JSONResponse
from dotenv import load_dotenv

load_dotenv()

# Configuration
APP_PASSWORD = os.getenv("APP_PASSWORD", "")  # Plain text password from env
SESSION_SECRET = os.getenv("SESSION_SECRET", secrets.token_hex(32))  # Secret for signing sessions
SESSION_DURATION_HOURS = int(os.getenv("SESSION_DURATION_HOURS", "24"))

# In-memory session store (for simplicity - could use Redis for multi-instance)
_active_sessions: dict[str, datetime] = {}


def is_auth_enabled() -> bool:
    """Check if authentication is enabled (password is set)."""
    return bool(APP_PASSWORD)


def verify_password(password: str) -> bool:
    """Verify the provided password against APP_PASSWORD."""
    if not APP_PASSWORD:
        return True  # No password set = allow all
    return hmac.compare_digest(password, APP_PASSWORD)


def create_session() -> str:
    """Create a new session token."""
    token = secrets.token_urlsafe(32)
    _active_sessions[token] = datetime.utcnow() + timedelta(hours=SESSION_DURATION_HOURS)
    # Clean up old sessions
    _cleanup_sessions()
    return token


def validate_session(token: str) -> bool:
    """Validate a session token."""
    if not token:
        return False
    expiry = _active_sessions.get(token)
    if not expiry:
        return False
    if datetime.utcnow() > expiry:
        # Session expired
        del _active_sessions[token]
        return False
    return True


def invalidate_session(token: str):
    """Invalidate a session (logout)."""
    _active_sessions.pop(token, None)


def _cleanup_sessions():
    """Remove expired sessions."""
    now = datetime.utcnow()
    expired = [t for t, exp in _active_sessions.items() if now > exp]
    for t in expired:
        del _active_sessions[t]


def get_session_token(request: Request) -> Optional[str]:
    """Extract session token from request (cookie or header)."""
    # Try cookie first
    token = request.cookies.get("session_token")
    if token:
        return token
    # Try Authorization header
    auth_header = request.headers.get("Authorization")
    if auth_header and auth_header.startswith("Bearer "):
        return auth_header[7:]
    return None


async def require_auth(request: Request):
    """Dependency to require authentication on routes."""
    if not is_auth_enabled():
        return True  # Auth disabled

    token = get_session_token(request)
    if not token or not validate_session(token):
        raise HTTPException(
            status_code=401,
            detail="Authentication required"
        )
    return True


def auth_required(func):
    """Decorator for routes that require authentication."""
    @wraps(func)
    async def wrapper(*args, request: Request = None, **kwargs):
        if is_auth_enabled():
            token = get_session_token(request)
            if not token or not validate_session(token):
                raise HTTPException(status_code=401, detail="Authentication required")
        return await func(*args, request=request, **kwargs)
    return wrapper


class AuthMiddleware:
    """Middleware to check authentication on all /api routes except /api/auth/*."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        path = scope["path"]

        # Skip auth for these paths
        skip_paths = [
            "/api/auth/",
            "/api/health",
            "/api/sync/stream/",   # SSE endpoints (EventSource doesn't support cookies)
            "/api/sync/events",
            "/api/reparse-stream/",
            "/docs",
            "/openapi.json",
            "/redoc",
        ]

        # Check if path should skip auth
        should_skip = any(path.startswith(p) for p in skip_paths)

        # Also skip non-API paths (frontend)
        if not path.startswith("/api/"):
            should_skip = True

        if should_skip or not is_auth_enabled():
            await self.app(scope, receive, send)
            return

        # Check authentication
        request = Request(scope, receive)
        token = get_session_token(request)

        if token and validate_session(token):
            await self.app(scope, receive, send)
            return

        # Return 401
        response = JSONResponse(
            status_code=401,
            content={"detail": "Authentication required"}
        )
        await response(scope, receive, send)
