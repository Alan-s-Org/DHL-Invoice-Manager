"""
Odoo authentication service using XML-RPC API.
Handles user authentication, session management, and credential validation.
"""
import os
import secrets
import logging
import xmlrpc.client
from datetime import datetime, timedelta, timezone
from typing import Optional, Tuple, Dict, Any

from sqlalchemy import func
from sqlalchemy.orm import Session

from .models import User, UserSession
from .crypto import encrypt_credential

logger = logging.getLogger("odoo-auth")

# Session configuration
SESSION_DURATION_HOURS = int(os.getenv("SESSION_DURATION_HOURS", "720"))  # 30 days


class OdooAuthService:
    """Service for Odoo-based authentication using XML-RPC API."""

    @staticmethod
    async def validate_odoo_credentials(
        odoo_url: str,
        username: str,
        password: str
    ) -> Tuple[bool, Optional[str], Optional[Dict[str, Any]]]:
        """
        Validate Odoo credentials using XML-RPC API.

        Args:
            odoo_url: Odoo server URL
            username: User's email/login
            password: User's password

        Returns:
            Tuple of (success, error_message, user_info)
        """
        try:
            # Normalize URL
            odoo_url = odoo_url.rstrip('/')

            # Get database name from URL or use default
            # Parse the Odoo DB from environment or derive from URL
            odoo_db = os.getenv("ODOO_DB", "irokoo-antelope-main-8818808")

            logger.info(f"[ODOO-AUTH] Validating credentials for {username} on {odoo_url}")

            # Connect to XML-RPC endpoint
            common = xmlrpc.client.ServerProxy(f'{odoo_url}/xmlrpc/2/common')

            # Try to authenticate
            uid = common.authenticate(odoo_db, username, password, {})

            if uid:
                logger.info(f"[ODOO-AUTH] Authentication successful for {username} (uid={uid})")

                # Get user info
                models = xmlrpc.client.ServerProxy(f'{odoo_url}/xmlrpc/2/object')
                user_data = models.execute_kw(
                    odoo_db, uid, password,
                    'res.users', 'read',
                    [[uid]],
                    {'fields': ['name', 'email', 'login']}
                )

                user_info = {
                    'uid': uid,
                    'name': user_data[0].get('name') if user_data else username,
                    'email': user_data[0].get('email') or user_data[0].get('login') if user_data else username
                }

                return True, None, user_info
            else:
                logger.warning(f"[ODOO-AUTH] Authentication failed for {username}")
                return False, "Identifiants invalides", None

        except xmlrpc.client.Fault as e:
            logger.error(f"[ODOO-AUTH] XML-RPC fault: {e}")
            if "Access Denied" in str(e):
                return False, "Identifiants invalides", None
            return False, f"Erreur Odoo: {e.faultString}", None

        except Exception as e:
            logger.error(f"[ODOO-AUTH] Error validating credentials: {e}")
            return False, f"Erreur de connexion: {str(e)}", None

    @staticmethod
    def find_user(db: Session, odoo_username: str) -> Optional[User]:
        """Local account for an Odoo login (older rows may only match by email)."""
        login = (odoo_username or "").strip()
        return (
            db.query(User).filter(func.lower(User.odoo_username) == login.lower()).first()
            or db.query(User).filter(func.lower(User.email) == login.lower()).first()
        )

    @staticmethod
    def create_or_update_user(
        db: Session,
        email: str,
        odoo_url: str,
        odoo_db: str,
        odoo_username: str,
        odoo_password: str,
        display_name: str = None
    ) -> User:
        """
        Create a new user or update existing one.

        Args:
            db: Database session
            email: User's email
            odoo_url: Odoo server URL
            odoo_db: Odoo database name
            odoo_username: Odoo username
            odoo_password: Odoo password
            display_name: Optional display name

        Returns:
            User object
        """
        # The account is the Odoo login that Odoo just accepted, never an
        # email sent by the client: otherwise anyone with a portal account
        # could take over another user's account by sending their email.
        user = OdooAuthService.find_user(db, odoo_username)

        # Encrypt password before storing
        encrypted_password = encrypt_credential(odoo_password)

        if user:
            # Update existing user
            user.odoo_url = odoo_url
            user.odoo_db = odoo_db
            user.odoo_username = odoo_username
            user.odoo_password_encrypted = encrypted_password
            if display_name:
                user.display_name = display_name
            user.last_login_at = datetime.now(timezone.utc)
        else:
            # Create new user
            user = User(
                email=email,
                odoo_url=odoo_url,
                odoo_db=odoo_db,
                odoo_username=odoo_username,
                odoo_password_encrypted=encrypted_password,
                display_name=display_name or email.split('@')[0],
                created_at=datetime.now(timezone.utc),
                last_login_at=datetime.now(timezone.utc)
            )
            db.add(user)

        db.commit()
        db.refresh(user)
        return user

    @staticmethod
    def create_session(
        db: Session,
        user: User,
        user_agent: str = None,
        ip_address: str = None
    ) -> str:
        """
        Create a new session for a user.

        Args:
            db: Database session
            user: User object
            user_agent: Client user agent
            ip_address: Client IP address

        Returns:
            Session token
        """
        token = secrets.token_urlsafe(32)
        expires_at = datetime.now(timezone.utc) + timedelta(hours=SESSION_DURATION_HOURS)

        session = UserSession(
            user_id=user.id,
            token=token,
            expires_at=expires_at,
            user_agent=user_agent,
            ip_address=ip_address,
            created_at=datetime.now(timezone.utc)
        )
        db.add(session)
        db.commit()

        return token

    @staticmethod
    def validate_session(db: Session, token: str) -> Optional[User]:
        """
        Validate a session token and return the user.

        Args:
            db: Database session
            token: Session token

        Returns:
            User object if valid, None otherwise
        """
        if not token:
            return None

        session = db.query(UserSession).filter(
            UserSession.token == token,
            UserSession.expires_at > datetime.now(timezone.utc)
        ).first()

        if not session:
            return None

        # Handle timezone-naive datetimes from database (migrated from MariaDB)
        expires_at = session.expires_at
        now = datetime.now(timezone.utc)
        if expires_at.tzinfo is None:
            # Make naive datetime timezone-aware (assume UTC)
            expires_at = expires_at.replace(tzinfo=timezone.utc)

        # Refresh session if less than 15 days remaining
        days_remaining = (expires_at - now).days
        if days_remaining < 15:
            session.expires_at = datetime.now(timezone.utc) + timedelta(hours=SESSION_DURATION_HOURS)
            db.commit()

        return session.user

    @staticmethod
    def invalidate_session(db: Session, token: str):
        """
        Invalidate a session token.

        Args:
            db: Database session
            token: Session token to invalidate
        """
        if not token:
            return

        session = db.query(UserSession).filter(UserSession.token == token).first()
        if session:
            db.delete(session)
            db.commit()

    @staticmethod
    def cleanup_expired_sessions(db: Session):
        """Remove all expired sessions from the database."""
        db.query(UserSession).filter(
            UserSession.expires_at < datetime.now(timezone.utc)
        ).delete()
        db.commit()
