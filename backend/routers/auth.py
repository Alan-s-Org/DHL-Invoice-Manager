"""API routes: auth."""
import os
from datetime import datetime, timezone
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from sqlalchemy.orm import Session

from ..database import get_db
from ..auth import (
    is_multi_tenant_mode,
    verify_legacy_password, create_legacy_session, validate_legacy_session,
    invalidate_legacy_session, get_session_token, get_server_odoo_url, is_login_allowed,
)
from ..odoo_auth import OdooAuthService
from pydantic import BaseModel


router = APIRouter()


# ============== Health Check ==============

@router.get("/api/health")
def health_check():
    """Health check endpoint."""
    return {"status": "healthy", "timestamp": datetime.now(timezone.utc).isoformat()}


# ============== Authentication ==============

class LegacyLoginRequest(BaseModel):
    password: str


class OdooLoginRequest(BaseModel):
    odoo_url: str
    username: str
    password: str
    email: Optional[str] = None  # Optional, defaults to username if email-like


@router.get("/api/auth/status")
async def auth_status(request: Request, db: Session = Depends(get_db)):
    """Check authentication status."""
    multi_tenant = is_multi_tenant_mode()
    token = get_session_token(request)

    if multi_tenant:
        # Multi-tenant mode: validate against database
        user = OdooAuthService.validate_session(db, token) if token else None
        return {
            "auth_enabled": True,
            "authenticated": user is not None,
            "multi_tenant": True,
            "user": {
                "email": user.email,
                "display_name": user.display_name,
                "company_name": user.company_name,
                "odoo_url": user.odoo_url
            } if user else None
        }
    else:
        # Legacy mode
        authenticated = token and validate_legacy_session(token)
        return {
            "auth_enabled": True,
            "authenticated": authenticated,
            "multi_tenant": False
        }


@router.post("/api/auth/login")
async def login(request: Request, response: Response, db: Session = Depends(get_db)):
    """Login endpoint - handles both legacy and multi-tenant modes."""
    body = await request.json()

    if is_multi_tenant_mode():
        # Multi-tenant: expect Odoo credentials. The Odoo URL comes from the
        # server config; a URL sent by the client is ignored, otherwise anyone
        # could log in against an Odoo server they control.
        odoo_url = get_server_odoo_url()
        username = body.get("username", "").strip()
        password = body.get("password", "")
        # The Odoo login is the identity; an "email" field from the client is
        # ignored (it was never checked against Odoo).

        if not username or not password:
            raise HTTPException(status_code=400, detail="Nom d'utilisateur et mot de passe requis")

        if not is_login_allowed(username):
            raise HTTPException(status_code=403, detail="Ce compte n'a pas accès à l'application")

        # Validate against Odoo
        success, error, user_info = await OdooAuthService.validate_odoo_credentials(
            odoo_url, username, password
        )

        if not success:
            raise HTTPException(status_code=401, detail=error or "Identifiants invalides")

        # Create or update user
        odoo_db = os.getenv("ODOO_DB", "irokoo-antelope-main-8818808")
        user = OdooAuthService.create_or_update_user(
            db=db,
            email=username,
            odoo_url=odoo_url,
            odoo_db=odoo_db,
            odoo_username=username,
            odoo_password=password,
            display_name=user_info.get("name") if user_info else None
        )

        # Create session
        user_agent = request.headers.get("user-agent")
        ip_address = request.client.host if request.client else None
        token = OdooAuthService.create_session(db, user, user_agent, ip_address)

    else:
        # Legacy mode: expect password only
        password = body.get("password", "")
        if not verify_legacy_password(password):
            raise HTTPException(status_code=401, detail="Mot de passe invalide")

        token = create_legacy_session()
        user = None

    # Detect if request is HTTPS
    is_https = request.url.scheme == "https" or request.headers.get("x-forwarded-proto") == "https"

    # Set cookie
    response.set_cookie(
        key="session_token",
        value=token,
        httponly=True,
        secure=is_https,
        samesite="lax",
        max_age=30 * 24 * 60 * 60  # 30 days
    )

    result = {"success": True, "token": token}
    if user:
        result["user"] = {
            "email": user.email,
            "display_name": user.display_name,
            "company_name": user.company_name
        }

    return result


@router.post("/api/auth/register")
async def register(request: Request, response: Response, db: Session = Depends(get_db)):
    """Register a new user with Odoo credentials (multi-tenant mode only)."""
    if not is_multi_tenant_mode():
        raise HTTPException(status_code=400, detail="Registration not available in legacy mode")

    body = await request.json()
    odoo_url = get_server_odoo_url()  # never the client's
    username = body.get("username", "").strip()
    password = body.get("password", "")

    if not username or not password:
        raise HTTPException(status_code=400, detail="Nom d'utilisateur et mot de passe requis")

    if not is_login_allowed(username):
        raise HTTPException(status_code=403, detail="Ce compte n'a pas accès à l'application")

    if OdooAuthService.find_user(db, username):
        raise HTTPException(status_code=400, detail="Un compte existe deja pour cet identifiant")

    # Validate against Odoo
    success, error, user_info = await OdooAuthService.validate_odoo_credentials(
        odoo_url, username, password
    )

    if not success:
        raise HTTPException(status_code=401, detail=error or "Impossible de valider les identifiants Odoo")

    # Create user
    user = OdooAuthService.create_or_update_user(
        db=db,
        email=username,
        odoo_url=odoo_url,
        odoo_db=os.getenv("ODOO_DB", "irokoo-antelope-main-8818808"),
        odoo_username=username,
        odoo_password=password,
        display_name=user_info.get("name") if user_info else None
    )

    # Create session
    user_agent = request.headers.get("user-agent")
    ip_address = request.client.host if request.client else None
    token = OdooAuthService.create_session(db, user, user_agent, ip_address)

    # Detect if request is HTTPS
    is_https = request.url.scheme == "https" or request.headers.get("x-forwarded-proto") == "https"

    # Set cookie
    response.set_cookie(
        key="session_token",
        value=token,
        httponly=True,
        secure=is_https,
        samesite="lax",
        max_age=30 * 24 * 60 * 60  # 30 days
    )

    return {
        "success": True,
        "token": token,
        "user": {
            "email": user.email,
            "display_name": user.display_name,
            "company_name": user.company_name
        }
    }


@router.post("/api/auth/logout")
async def logout(request: Request, response: Response, db: Session = Depends(get_db)):
    """Logout and invalidate session."""
    token = get_session_token(request)

    if token:
        if is_multi_tenant_mode():
            OdooAuthService.invalidate_session(db, token)
        else:
            invalidate_legacy_session(token)

    response.delete_cookie(key="session_token")
    return {"success": True}
