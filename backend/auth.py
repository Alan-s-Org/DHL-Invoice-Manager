"""Authentication middleware for the DHL Invoice Manager.

Supports two modes:
1. Legacy single-user mode (APP_PASSWORD set) - backward compatible
2. Multi-tenant mode (no APP_PASSWORD) - users login with Odoo credentials
"""
import os
import secrets
import hmac
import logging
from datetime import datetime, timedelta, timezone
from typing import Optional
from functools import wraps

from fastapi import Request, HTTPException, Depends
from fastapi.responses import JSONResponse
from sqlalchemy.orm import Session
from dotenv import load_dotenv

from .database import SessionLocal
from .odoo_auth import OdooAuthService
from .models import User, UserSession
from .seer import SeerAuthService, seer_can_access

load_dotenv()

logger = logging.getLogger("auth")

# Configuration
APP_PASSWORD = os.getenv("APP_PASSWORD", "")  # If set, use legacy single-user mode
SESSION_DURATION_HOURS = int(os.getenv("SESSION_DURATION_HOURS", "720"))  # 30 days default

# Sentinel user_id for legacy (single-user) sessions stored in DB.
# Legacy mode has no User rows, so we use 0 as a convention.
LEGACY_SESSION_USER_ID = None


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
    """Create a new session token (legacy mode). Persisted in database."""
    token = secrets.token_urlsafe(32)
    expires_at = datetime.now(timezone.utc) + timedelta(hours=SESSION_DURATION_HOURS)

    db = SessionLocal()
    try:
        session = UserSession(
            user_id=LEGACY_SESSION_USER_ID,
            token=token,
            expires_at=expires_at,
            created_at=datetime.now(timezone.utc),
        )
        db.add(session)
        db.commit()
        _cleanup_legacy_sessions(db)
    except Exception as e:
        logger.warning(f"[AUTH] Failed to persist legacy session: {e}")
        db.rollback()
    finally:
        db.close()

    return token


def validate_legacy_session(token: str) -> bool:
    """Validate a session token (legacy mode). Reads from database."""
    if not token:
        return False

    db = SessionLocal()
    try:
        session = db.query(UserSession).filter(
            UserSession.token == token,
            UserSession.user_id.is_(LEGACY_SESSION_USER_ID),
        ).first()

        if not session:
            return False

        # Handle timezone-naive datetimes from database
        expires_at = session.expires_at
        now = datetime.now(timezone.utc)
        if expires_at.tzinfo is None:
            expires_at = expires_at.replace(tzinfo=timezone.utc)

        if now > expires_at:
            db.delete(session)
            db.commit()
            return False

        # Refresh session if less than 15 days remaining
        days_remaining = (expires_at - now).days
        if days_remaining < 15:
            session.expires_at = datetime.now(timezone.utc) + timedelta(hours=SESSION_DURATION_HOURS)
            db.commit()

        return True
    except Exception as e:
        logger.warning(f"[AUTH] Error validating legacy session: {e}")
        return False
    finally:
        db.close()


def invalidate_legacy_session(token: str):
    """Invalidate a session (legacy mode)."""
    if not token:
        return
    db = SessionLocal()
    try:
        session = db.query(UserSession).filter(
            UserSession.token == token,
            UserSession.user_id.is_(LEGACY_SESSION_USER_ID),
        ).first()
        if session:
            db.delete(session)
            db.commit()
    except Exception as e:
        logger.warning(f"[AUTH] Error invalidating legacy session: {e}")
    finally:
        db.close()


def _cleanup_legacy_sessions(db: Session):
    """Remove expired legacy sessions from the database."""
    try:
        db.query(UserSession).filter(
            UserSession.user_id.is_(LEGACY_SESSION_USER_ID),
            UserSession.expires_at < datetime.now(timezone.utc),
        ).delete()
        db.commit()
    except Exception:
        db.rollback()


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
    """Get the current authenticated user from request.

    Seer sessions resolve to the OWNER's User so every data endpoint is
    transparently scoped to the owner's data. Route-level permission checks
    for seers happen in AuthMiddleware before the endpoint runs.
    """
    if not is_multi_tenant_mode():
        return None  # Legacy mode has no User object

    token = get_session_token(request)
    if not token:
        return None

    db = SessionLocal()
    try:
        user = OdooAuthService.validate_session(db, token)
        if user:
            return user
        _, owner = SeerAuthService.validate_session(db, token)
        return owner
    finally:
        db.close()


def get_current_seer(request: Request):
    """Get the seer behind the current session, or None for owner sessions."""
    if not is_multi_tenant_mode():
        return None
    token = get_session_token(request)
    if not token:
        return None
    db = SessionLocal()
    try:
        seer, _ = SeerAuthService.validate_session(db, token)
        return seer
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
            seer = None
            if not user:
                seer, user = SeerAuthService.validate_session(db, token)
            if not user:
                raise HTTPException(status_code=401, detail="Authentication required")
            # Attach user to request state for later use
            request.state.user = user
            request.state.user_id = user.id
            request.state.seer = seer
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
                    scope['state']['seer'] = None
                    await self.app(scope, receive, send)
                    return

                # Seer session? Enforce granular route permissions, then run
                # the request as the owner (data endpoints scope by owner).
                seer, owner = SeerAuthService.validate_session(db, token)
                if seer and owner:
                    allowed, denied_label = seer_can_access(seer, path, scope.get("method", "GET"))
                    if not allowed:
                        response = JSONResponse(
                            status_code=403,
                            content={
                                "detail": f"Acces non autorise pour votre compte observateur (permission requise : {denied_label})",
                                "seer_permission_denied": denied_label,
                            },
                        )
                        await response(scope, receive, send)
                        return
                    scope['state'] = scope.get('state', {})
                    scope['state']['user'] = owner
                    scope['state']['user_id'] = owner.id
                    scope['state']['seer'] = seer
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
