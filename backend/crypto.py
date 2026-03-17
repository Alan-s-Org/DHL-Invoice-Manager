"""Encryption utilities for storing sensitive data like Odoo credentials."""
import os
import logging
import base64
import secrets
from cryptography.fernet import Fernet
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.kdf.pbkdf2 import PBKDF2HMAC
from dotenv import load_dotenv

load_dotenv()

logger = logging.getLogger("crypto")

# Get or generate encryption key
_ENCRYPTION_KEY = os.getenv("ENCRYPTION_KEY", "")

# Cached Fernet instance (must be stable across calls)
_fernet_instance: Fernet = None

def _get_fernet() -> Fernet:
    """Get Fernet cipher with the configured key."""
    global _fernet_instance
    if _fernet_instance is not None:
        return _fernet_instance

    if not _ENCRYPTION_KEY:
        logger.warning(
            "[CRYPTO] ENCRYPTION_KEY not set! Generating a temporary key. "
            "Encrypted data will NOT survive container restarts. "
            "Set ENCRYPTION_KEY in your environment for persistence."
        )
        key = Fernet.generate_key()
    else:
        # Derive a proper Fernet key from the configured key
        kdf = PBKDF2HMAC(
            algorithm=hashes.SHA256(),
            length=32,
            salt=b"dhl_invoice_manager_salt",  # Static salt is OK since we use random key
            iterations=100000,
        )
        key = base64.urlsafe_b64encode(kdf.derive(_ENCRYPTION_KEY.encode()))

    _fernet_instance = Fernet(key)
    return _fernet_instance


def encrypt_credential(plaintext: str) -> str:
    """Encrypt a credential for storage in database."""
    if not plaintext:
        return ""
    fernet = _get_fernet()
    encrypted = fernet.encrypt(plaintext.encode())
    return base64.urlsafe_b64encode(encrypted).decode()


def decrypt_credential(encrypted: str) -> str:
    """Decrypt a credential from database."""
    if not encrypted:
        return ""
    try:
        fernet = _get_fernet()
        encrypted_bytes = base64.urlsafe_b64decode(encrypted.encode())
        decrypted = fernet.decrypt(encrypted_bytes)
        return decrypted.decode()
    except Exception:
        # Decryption failed - possibly wrong key or corrupted data
        return ""


def generate_encryption_key() -> str:
    """Generate a new encryption key for ENCRYPTION_KEY env var."""
    return secrets.token_urlsafe(32)
