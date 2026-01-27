"""Authentication middleware for the DHL Invoice Manager.

Supports two modes:
1. Legacy single-user mode (APP_PASSWORD set) - backward compatible
2. Multi-tenant mode (no APP_PASSWORD) - users login with Odoo credentials
"""
import os
import secrets
import hmac
from datetime import datetime, timedelta, timezone
from typing import Optional
from functools import wraps

from fastapi import Request, HTTPException, Depends
from fastapi.responses import JSONResponse
from sqlalchemy.orm import Session
from dotenv import load_dotenv

from .database import SessionLocal
from .odoo_auth import OdooAuthService
from .models import User

load_dotenv()

# Configuration
APP_PASSWORD = os.getenv("APP_PASSWORD", "")  # If set, use legacy single-user mode
SESSION_DURATION_HOURS = int(os.getenv("SESSION_DURATION_HOURS", "720"))  # 30 days default

# In-memory session store for legacy mode
_legacy_sessions: dict[str, datetime] = {}


def is_multi_tenant_mode() -> bool:
    """Check if running in multi-tenant mode (no APP_PASSWORD)."""
    return not APP_PASSWORD


def is_auth_enabled() -> bool:
    """Check if authentication is enabled."""
    # Auth is always enabled in multi-tenant mode
    # In legacy mode, auth is enabled only if APP_PASSWORD is set
    return True  # Always require auth now


# ============== LEGACY MODE FUNCTIONS ==============

def verify_legacy_password(password: str) -> bool:
    """Verify password against APP_PASSWORD (legacy mode)."""
    if not APP_PASSWORD:
        return False
    return hmac.compare_digest(password, APP_PASSWORD)


def create_legacy_session() -> str:
    """Create a new session token (legacy mode)."""
    token = secrets.token_urlsafe(32)
    _legacy_sessions[token] = datetime.now(timezone.utc) + timedelta(hours=SESSION_DURATION_HOURS)
    _cleanup_legacy_sessions()
    return token


def validate_legacy_session(token: str) -> bool:
    """Validate a session token (legacy mode)."""
    if not token:
        return False
    expiry = _legacy_sessions.get(token)
    if not expiry:
        return False
    if datetime.now(timezone.utc) > expiry:
        del _legacy_sessions[token]
        return False
    # Refresh session if less than 15 days remaining
    days_remaining = (expiry - datetime.now(timezone.utc)).days
    if days_remaining < 15:
        _legacy_sessions[token] = datetime.now(timezone.utc) + timedelta(hours=SESSION_DURATION_HOURS)
    return True


def invalidate_legacy_session(token: str):
    """Invalidate a session (legacy mode)."""
    _legacy_sessions.pop(token, None)


def _cleanup_legacy_sessions():
    """Remove expired sessions (legacy mode)."""
    now = datetime.now(timezone.utc)
    expired = [t for t, exp in _legacy_sessions.items() if now > exp]
    for t in expired:
        del _legacy_sessions[t]


# ============== COMMON FUNCTIONS ==============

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


def get_current_user(request: Request) -> Optional[User]:
    """Get the current authenticated user from request."""
    if not is_multi_tenant_mode():
        return None  # Legacy mode has no User object

    token = get_session_token(request)
    if not token:
        return None

    db = SessionLocal()
    try:
        user = OdooAuthService.validate_session(db, token)
        return user
    finally:
        db.close()


def get_current_user_id(request: Request) -> Optional[int]:
    """Get the current user's ID from request."""
    user = get_current_user(request)
    return user.id if user else None


async def require_auth(request: Request) -> bool:
    """Dependency to require authentication on routes."""
    token = get_session_token(request)

    if is_multi_tenant_mode():
        # Multi-tenant: validate against database
        db = SessionLocal()
        try:
            user = OdooAuthService.validate_session(db, token)
            if not user:
                raise HTTPException(status_code=401, detail="Authentication required")
            # Attach user to request state for later use
            request.state.user = user
            request.state.user_id = user.id
        finally:
            db.close()
    else:
        # Legacy mode
        if not token or not validate_legacy_session(token):
            raise HTTPException(status_code=401, detail="Authentication required")
        request.state.user = None
        request.state.user_id = None

    return True


def get_db_for_user(request: Request):
    """Get database session with user context."""
    db = SessionLocal()
    try:
        # Attach user_id to session for filtering
        user_id = getattr(request.state, 'user_id', None)
        db.info['user_id'] = user_id
        yield db
    finally:
        db.close()


class AuthMiddleware:
    """Middleware to check authentication on all /api routes."""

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
            "/api/tracking/reparse-receipts",  # Admin maintenance endpoint
            "/api/tracking/assign-user",       # Admin endpoint to fix shipment ownership
            "/docs",
            "/openapi.json",
            "/redoc",
        ]

        # Check if path should skip auth
        should_skip = any(path.startswith(p) for p in skip_paths)

        # Also skip non-API paths (frontend)
        if not path.startswith("/api/"):
            should_skip = True

        if should_skip:
            await self.app(scope, receive, send)
            return

        # Check authentication
        request = Request(scope, receive)
        token = get_session_token(request)

        if is_multi_tenant_mode():
            # Multi-tenant: validate against database
            db = SessionLocal()
            try:
                user = OdooAuthService.validate_session(db, token)
                if user:
                    # Attach user info to scope for downstream use
                    scope['state'] = scope.get('state', {})
                    scope['state']['user'] = user
                    scope['state']['user_id'] = user.id
                    await self.app(scope, receive, send)
                    return
            finally:
                db.close()
        else:
            # Legacy mode
            if token and validate_legacy_session(token):
                scope['state'] = scope.get('state', {})
                scope['state']['user'] = None
                scope['state']['user_id'] = None
                await self.app(scope, receive, send)
                return

        # Return 401
        response = JSONResponse(
            status_code=401,
            content={"detail": "Authentication required"}
        )
        await response(scope, receive, send)
