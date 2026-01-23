"""Odoo authentication service for multi-tenant support."""
import asyncio
import logging
import secrets
from datetime import datetime, timedelta
from typing import Optional, Tuple
from playwright.async_api import async_playwright, TimeoutError as PlaywrightTimeout
from sqlalchemy.orm import Session

from .models import User, UserSession
from .crypto import encrypt_credential, decrypt_credential

logger = logging.getLogger("odoo-auth")

# Session settings
SESSION_DURATION_HOURS = 720  # 30 days
LOGIN_TIMEOUT = 30000  # 30 seconds


class OdooAuthService:
    """Service to authenticate users against their Odoo instance."""

    @staticmethod
    async def validate_odoo_credentials(
        odoo_url: str,
        username: str,
        password: str
    ) -> Tuple[bool, Optional[str], Optional[dict]]:
        """
        Validate Odoo credentials by attempting login.

        Returns:
            Tuple of (success, error_message, user_info)
        """
        playwright = None
        browser = None

        try:
            # Normalize URL
            odoo_url = odoo_url.rstrip('/')
            if not odoo_url.startswith('http'):
                odoo_url = f"https://{odoo_url}"

            logger.info(f"[ODOO-AUTH] Validating credentials for {username} at {odoo_url}")

            playwright = await async_playwright().start()
            browser = await playwright.chromium.launch(headless=True)
            page = await browser.new_page()
            page.set_default_timeout(LOGIN_TIMEOUT)

            # Navigate to login page
            login_url = f"{odoo_url}/web/login"
            logger.info(f"[ODOO-AUTH] Navigating to {login_url}")

            await page.goto(login_url, timeout=LOGIN_TIMEOUT)

            # Fill login form
            await page.fill('input[name="login"]', username)
            await page.fill('input[name="password"]', password)
            await page.click('button[type="submit"]')

            # Wait for navigation
            await page.wait_for_load_state("networkidle", timeout=LOGIN_TIMEOUT)

            # Check if login was successful
            current_url = page.url

            # If we're redirected to an error page or still on login
            if "/web/login" in current_url:
                # Check for error message
                error_elem = await page.query_selector('.alert-danger, .o_login_error')
                if error_elem:
                    error_text = await error_elem.inner_text()
                    logger.warning(f"[ODOO-AUTH] Login failed: {error_text}")
                    return False, "Identifiants Odoo invalides", None
                return False, "Identifiants Odoo invalides", None

            # Login successful - try to get user info
            user_info = {}

            # Try to get user name from the page
            try:
                user_menu = await page.query_selector('.o_user_menu .dropdown-toggle, .o_user_menu span')
                if user_menu:
                    user_info['display_name'] = await user_menu.inner_text()
            except Exception:
                pass

            # Try to get company name
            try:
                company_elem = await page.query_selector('.o_company_hub_title, .o_switch_company_menu')
                if company_elem:
                    user_info['company_name'] = await company_elem.inner_text()
            except Exception:
                pass

            logger.info(f"[ODOO-AUTH] Login successful for {username}")
            return True, None, user_info

        except PlaywrightTimeout:
            logger.error(f"[ODOO-AUTH] Timeout connecting to {odoo_url}")
            return False, "Impossible de se connecter au serveur Odoo (timeout)", None
        except Exception as e:
            logger.error(f"[ODOO-AUTH] Error validating credentials: {e}")
            return False, f"Erreur de connexion: {str(e)}", None
        finally:
            if browser:
                await browser.close()
            if playwright:
                await playwright.stop()

    @staticmethod
    def create_or_update_user(
        db: Session,
        email: str,
        odoo_url: str,
        odoo_username: str,
        odoo_password: str,
        user_info: Optional[dict] = None
    ) -> User:
        """Create a new user or update existing one."""
        # Normalize URL
        odoo_url = odoo_url.rstrip('/')
        if not odoo_url.startswith('http'):
            odoo_url = f"https://{odoo_url}"

        # Check if user exists
        user = db.query(User).filter(User.email == email).first()

        if user:
            # Update existing user
            user.odoo_url = odoo_url
            user.odoo_username = odoo_username
            user.odoo_password_encrypted = encrypt_credential(odoo_password)
            user.is_verified = True
            user.last_login_at = datetime.utcnow()
            if user_info:
                if user_info.get('display_name'):
                    user.display_name = user_info['display_name']
                if user_info.get('company_name'):
                    user.company_name = user_info['company_name']
        else:
            # Create new user
            user = User(
                email=email,
                odoo_url=odoo_url,
                odoo_username=odoo_username,
                odoo_password_encrypted=encrypt_credential(odoo_password),
                display_name=user_info.get('display_name') if user_info else None,
                company_name=user_info.get('company_name') if user_info else None,
                is_verified=True,
                last_login_at=datetime.utcnow()
            )
            db.add(user)

        db.commit()
        db.refresh(user)
        return user

    @staticmethod
    def create_session(
        db: Session,
        user: User,
        user_agent: Optional[str] = None,
        ip_address: Optional[str] = None
    ) -> str:
        """Create a new session for the user."""
        # Generate session token
        token = secrets.token_urlsafe(48)
        expires_at = datetime.utcnow() + timedelta(hours=SESSION_DURATION_HOURS)

        # Create session record
        session = UserSession(
            user_id=user.id,
            token=token,
            expires_at=expires_at,
            user_agent=user_agent,
            ip_address=ip_address
        )
        db.add(session)
        db.commit()

        # Clean up old sessions for this user (keep last 5)
        old_sessions = (
            db.query(UserSession)
            .filter(UserSession.user_id == user.id)
            .order_by(UserSession.created_at.desc())
            .offset(5)
            .all()
        )
        for old_session in old_sessions:
            db.delete(old_session)
        db.commit()

        return token

    @staticmethod
    def validate_session(db: Session, token: str) -> Optional[User]:
        """Validate session token and return user if valid."""
        if not token:
            return None

        session = (
            db.query(UserSession)
            .filter(UserSession.token == token)
            .first()
        )

        if not session:
            return None

        if datetime.utcnow() > session.expires_at:
            # Session expired - delete it
            db.delete(session)
            db.commit()
            return None

        # Get user
        user = db.query(User).filter(User.id == session.user_id).first()
        if not user or not user.is_active:
            return None

        # Refresh session if less than 15 days remaining
        days_remaining = (session.expires_at - datetime.utcnow()).days
        if days_remaining < 15:
            session.expires_at = datetime.utcnow() + timedelta(hours=SESSION_DURATION_HOURS)
            db.commit()

        return user

    @staticmethod
    def invalidate_session(db: Session, token: str):
        """Invalidate a session (logout)."""
        session = db.query(UserSession).filter(UserSession.token == token).first()
        if session:
            db.delete(session)
            db.commit()

    @staticmethod
    def invalidate_all_user_sessions(db: Session, user_id: int):
        """Invalidate all sessions for a user."""
        db.query(UserSession).filter(UserSession.user_id == user_id).delete()
        db.commit()

    @staticmethod
    def get_user_odoo_credentials(user: User) -> Tuple[str, str, str]:
        """Get decrypted Odoo credentials for a user."""
        return (
            user.odoo_url,
            user.odoo_username,
            decrypt_credential(user.odoo_password_encrypted)
        )

    @staticmethod
    def cleanup_expired_sessions(db: Session):
        """Remove all expired sessions."""
        db.query(UserSession).filter(UserSession.expires_at < datetime.utcnow()).delete()
        db.commit()
