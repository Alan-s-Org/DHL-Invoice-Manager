"""Seer (observateur) support: viewer accounts with granular permissions.

A "seer" is someone who asked to *see* an owner's data. The lifecycle is:

    request (pending) -> approved | refused
    approved          -> revoked (and back to approved)

Approved seers sign in with email + password (chosen at request time) and get
a session scoped to the owner's data. Every /api route they hit is checked
against their permission set (deny by default).

This module holds:
- password hashing (PBKDF2, stdlib only)
- the permission catalog (sections / actions / presets) shared with the admin UI
- the route -> permission map enforced by the auth middleware
- SeerAuthService: request submission, login, session validation, audit logging
"""
import os
import re
import json
import hmac
import hashlib
import secrets
import logging
from datetime import datetime, timedelta, timezone
from typing import Optional, Tuple, Dict, Any, List

from sqlalchemy import func
from sqlalchemy.orm import Session

from .models import Seer, SeerSession, SeerAuditLog, User

logger = logging.getLogger("seer")

SESSION_DURATION_HOURS = int(os.getenv("SESSION_DURATION_HOURS", "720"))  # 30 days
# Seer sessions are deliberately shorter-lived than owner sessions by default.
SEER_SESSION_DURATION_HOURS = int(os.getenv("SEER_SESSION_DURATION_HOURS", str(min(SESSION_DURATION_HOURS, 168))))

PBKDF2_ITERATIONS = 260_000


# ============== PASSWORD HASHING (stdlib only) ==============

def hash_password(password: str) -> str:
    """Hash a password with PBKDF2-SHA256 and a random salt."""
    salt = secrets.token_hex(16)
    digest = hashlib.pbkdf2_hmac(
        "sha256", password.encode("utf-8"), salt.encode("utf-8"), PBKDF2_ITERATIONS
    ).hex()
    return f"pbkdf2_sha256${PBKDF2_ITERATIONS}${salt}${digest}"


def verify_password(password: str, stored: str) -> bool:
    """Verify a password against a stored PBKDF2 hash (constant-time compare)."""
    try:
        algo, iterations, salt, digest = stored.split("$")
        if algo != "pbkdf2_sha256":
            return False
        candidate = hashlib.pbkdf2_hmac(
            "sha256", password.encode("utf-8"), salt.encode("utf-8"), int(iterations)
        ).hex()
        return hmac.compare_digest(candidate, digest)
    except (ValueError, AttributeError):
        return False


# ============== PERMISSION CATALOG ==============

PERMISSION_SECTIONS = [
    {"key": "dashboard", "label": "Accueil", "description": "Tableau de bord et statistiques generales"},
    {"key": "tracking", "label": "Tracking", "description": "Suivi des expeditions en cours"},
    {"key": "invoices", "label": "Factures", "description": "Consultation des factures FRET et FDDQ"},
    {"key": "shipments", "label": "Expeditions", "description": "Expeditions et envois (entrants / sortants)"},
    {"key": "accounting", "label": "Comptabilite", "description": "Syntheses comptables et factures en retard"},
]

PERMISSION_ACTIONS = [
    {"key": "view_pdf", "label": "Voir les PDF", "description": "Ouvrir et telecharger les documents PDF"},
    {"key": "pay", "label": "Payer les factures", "description": "Generer des liens de paiement PayZen"},
    {"key": "sync", "label": "Synchroniser Odoo", "description": "Lancer / suivre les synchronisations Odoo"},
    {"key": "edit", "label": "Modifier les donnees", "description": "Modifier ou supprimer factures et expeditions"},
    {"key": "notes", "label": "Gerer les notes", "description": "Ajouter, modifier et supprimer des notes"},
    {"key": "upload", "label": "Televerser des documents", "description": "Ajouter des preuves de paiement et recus"},
    {"key": "export", "label": "Exporter la comptabilite", "description": "Telecharger les exports CSV comptables"},
    {"key": "manage_tracking", "label": "Gerer le tracking", "description": "Ajouter, rafraichir et supprimer des suivis"},
]

SECTION_KEYS = [s["key"] for s in PERMISSION_SECTIONS]
ACTION_KEYS = [a["key"] for a in PERMISSION_ACTIONS]

PERMISSION_PRESETS = {
    "lecture": {
        "label": "Lecture seule",
        "description": "Tout consulter, aucune action",
        "sections": list(SECTION_KEYS),
        "actions": ["view_pdf"],
    },
    "comptable": {
        "label": "Comptable",
        "description": "Factures et comptabilite, avec PDF et exports",
        "sections": ["dashboard", "invoices", "accounting"],
        "actions": ["view_pdf", "export"],
    },
    "gestionnaire": {
        "label": "Gestionnaire",
        "description": "Tout consulter et gerer, sans synchronisation Odoo",
        "sections": list(SECTION_KEYS),
        "actions": [k for k in ACTION_KEYS if k != "sync"],
    },
    "complet": {
        "label": "Acces complet",
        "description": "Toutes les sections et toutes les actions",
        "sections": list(SECTION_KEYS),
        "actions": list(ACTION_KEYS),
    },
}

DEFAULT_PRESET = "lecture"


def normalize_permissions(raw: Any) -> Dict[str, List[str]]:
    """Sanitize a permissions payload to known keys, preserving catalog order."""
    if not isinstance(raw, dict):
        raw = {}
    sections = raw.get("sections") or []
    actions = raw.get("actions") or []
    if not isinstance(sections, list):
        sections = []
    if not isinstance(actions, list):
        actions = []
    return {
        "sections": [k for k in SECTION_KEYS if k in sections],
        "actions": [k for k in ACTION_KEYS if k in actions],
    }


def merge_permissions(base: Dict[str, List[str]], extra: Dict[str, List[str]], mode: str = "replace") -> Dict[str, List[str]]:
    """Combine two permission sets: replace, merge (union) or remove (difference)."""
    base = normalize_permissions(base)
    extra = normalize_permissions(extra)
    if mode == "merge":
        return normalize_permissions({
            "sections": base["sections"] + extra["sections"],
            "actions": base["actions"] + extra["actions"],
        })
    if mode == "remove":
        return {
            "sections": [k for k in base["sections"] if k not in extra["sections"]],
            "actions": [k for k in base["actions"] if k not in extra["actions"]],
        }
    return extra  # replace


def get_seer_permissions(seer: Seer) -> Dict[str, List[str]]:
    """Parse the permissions JSON stored on a seer row."""
    try:
        return normalize_permissions(json.loads(seer.permissions or "{}"))
    except (ValueError, TypeError):
        return {"sections": [], "actions": []}


def permissions_catalog() -> Dict[str, Any]:
    """Catalog shared with the admin UI (single source of truth)."""
    return {
        "sections": PERMISSION_SECTIONS,
        "actions": PERMISSION_ACTIONS,
        "presets": PERMISSION_PRESETS,
        "default_preset": DEFAULT_PRESET,
    }


# ============== ROUTE -> PERMISSION MAP ==============

ALLOW = "__allow__"
DENY = "__deny__"

# Ordered rules: first match wins. methods=None matches every method.
# Anything not matched is DENIED for seers (safe default).
_ROUTE_RULES = [
    # Administration / maintenance / debug: jamais accessibles aux seers
    (None, r"^/api/admin", DENY),
    (None, r"^/api/debug", DENY),
    (None, r"^/api/reparse", DENY),
    (None, r"^/api/fix-amounts", DENY),
    (None, r"^/api/invoices/deduplicate", DENY),
    (None, r"^/api/tracking/assign-user", DENY),
    (None, r"^/api/tracking/reparse-receipts", DENY),
    (None, r"^/api/push", DENY),

    # Synchronisation Odoo (y compris statut et configuration auto)
    (None, r"^/api/sync", "action:sync"),
    ({"POST"}, r"^/api/invoices/fddq/(\d+/)?resync", "action:sync"),

    # Paiement
    ({"POST"}, r"^/api/invoices/[^/]+/\d+/payment-url$", "action:pay"),
    ({"POST"}, r"^/api/invoices/overdue/payment-url$", "action:pay"),
    ({"POST"}, r"^/api/payment-return$", "action:pay"),

    # Factures (rafraichissement de statut = consultation)
    ({"POST"}, r"^/api/invoices/refresh-payment-status$", "section:invoices"),
    ({"POST"}, r"^/api/invoices/[^/]+/\d+/check-odoo-status$", "section:invoices"),
    ({"PATCH"}, r"^/api/invoices/", "action:edit"),
    ({"GET"}, r"^/api/invoices/", "section:invoices"),
    ({"GET"}, r"^/api/v2/invoices/", "section:invoices"),
    ({"GET"}, r"^/api/matches", "section:invoices"),
    ({"GET"}, r"^/api/fret/\d+/shipments", "section:invoices"),

    # Documents PDF et preuves de paiement
    ({"GET"}, r"^/api/pdf/", "action:view_pdf"),
    ({"GET"}, r"^/api/payment-proof/\d+$", "action:view_pdf"),
    ({"GET"}, r"^/api/tracking/\d+/receipt$", "action:view_pdf"),
    ({"POST", "DELETE"}, r"^/api/payment-proof/", "action:upload"),

    # Notes (lecture liee aux factures, ecriture = action dediee)
    ({"GET"}, r"^/api/notes/", "section:invoices"),
    ({"POST", "PUT", "DELETE"}, r"^/api/notes/", "action:notes"),
    ({"POST", "DELETE"}, r"^/api/v2/shipments/\d+/notes", "action:notes"),

    # Expeditions
    ({"PATCH", "DELETE"}, r"^/api/v2/shipments/\d+$", "action:edit"),
    ({"GET"}, r"^/api/shipments", "section:shipments"),
    ({"GET"}, r"^/api/v2/shipments", "section:shipments"),
    ({"GET"}, r"^/api/v2/outgoing-shipments", "section:shipments"),
    ({"GET"}, r"^/api/awb/", "section:shipments"),

    # Comptabilite
    ({"GET"}, r"^/api/accounting/export", "action:export"),
    ({"GET"}, r"^/api/accounting/", "section:accounting"),
    ({"GET"}, r"^/api/v2/accounting/", "section:accounting"),

    # Tracking : lecture par section, mutations par action dediee
    ({"GET"}, r"^/api/tracking", "section:tracking"),
    (None, r"^/api/tracking", "action:manage_tracking"),

    # Tableau de bord et utilitaires
    ({"GET"}, r"^/api/stats$", "section:dashboard"),
    ({"GET"}, r"^/api/exchange-rate$", ALLOW),
]

_COMPILED_RULES = [
    (methods, re.compile(pattern), perm) for methods, pattern, perm in _ROUTE_RULES
]

# Human-readable labels for 403 messages
_PERM_LABELS = {f"section:{s['key']}": s["label"] for s in PERMISSION_SECTIONS}
_PERM_LABELS.update({f"action:{a['key']}": a["label"] for a in PERMISSION_ACTIONS})


def required_permission(path: str, method: str) -> str:
    """Resolve the permission a seer needs for this route (ALLOW/DENY/perm key)."""
    method = method.upper()
    for methods, regex, perm in _COMPILED_RULES:
        if methods is not None and method not in methods:
            continue
        if regex.match(path):
            return perm
    return DENY


def seer_can_access(seer: Seer, path: str, method: str) -> Tuple[bool, Optional[str]]:
    """Check a seer's permissions against a route.

    Returns (allowed, denied_permission_label).
    """
    perm = required_permission(path, method)
    if perm == ALLOW:
        return True, None
    if perm == DENY:
        return False, "administration"
    kind, _, key = perm.partition(":")
    perms = get_seer_permissions(seer)
    bucket = perms["sections"] if kind == "section" else perms["actions"]
    if key in bucket:
        return True, None
    return False, _PERM_LABELS.get(perm, key)


# ============== SERVICE ==============

def _ensure_aware(dt: Optional[datetime]) -> Optional[datetime]:
    if dt is not None and dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt


def seer_is_expired(seer: Seer) -> bool:
    expires_at = _ensure_aware(seer.expires_at)
    return expires_at is not None and datetime.now(timezone.utc) > expires_at


class SeerAuthService:
    """Seer request submission, login and session validation."""

    # Login error codes -> French messages surfaced to the login form
    LOGIN_MESSAGES = {
        "pending": "Votre demande d'acces est en attente d'approbation.",
        "refused": "Votre demande d'acces a ete refusee.",
        "revoked": "Votre acces a ete revoque. Contactez l'administrateur.",
        "expired": "Votre acces a expire. Contactez l'administrateur.",
        "invalid": "Identifiants invalides",
    }

    @staticmethod
    def find_by_email(db: Session, email: str) -> Optional[Seer]:
        if not email:
            return None
        return db.query(Seer).filter(func.lower(Seer.email) == email.strip().lower()).first()

    @staticmethod
    def authenticate(db: Session, email: str, password: str) -> Tuple[Optional[Seer], Optional[str]]:
        """Return (seer, None) on success or (None, error_code)."""
        seer = SeerAuthService.find_by_email(db, email)
        if not seer:
            return None, "invalid"
        if not verify_password(password, seer.password_hash):
            return None, "invalid"
        if seer.status == "pending":
            return None, "pending"
        if seer.status == "refused":
            return None, "refused"
        if seer.status == "revoked":
            return None, "revoked"
        if seer.status != "approved":
            return None, "invalid"
        if seer_is_expired(seer):
            return None, "expired"
        return seer, None

    @staticmethod
    def create_session(db: Session, seer: Seer, user_agent: str = None, ip_address: str = None) -> str:
        token = secrets.token_urlsafe(32)
        session = SeerSession(
            seer_id=seer.id,
            token=token,
            expires_at=datetime.now(timezone.utc) + timedelta(hours=SEER_SESSION_DURATION_HOURS),
            user_agent=(user_agent or "")[:500] or None,
            ip_address=(ip_address or "")[:50] or None,
            created_at=datetime.now(timezone.utc),
        )
        seer.last_login_at = datetime.now(timezone.utc)
        seer.login_count = (seer.login_count or 0) + 1
        db.add(session)
        db.commit()
        return token

    @staticmethod
    def validate_session(db: Session, token: str) -> Tuple[Optional[Seer], Optional[User]]:
        """Validate a seer session token.

        Returns (seer, owner) when the session, the seer and its owner are all
        valid; (None, None) otherwise. Re-checks status and expiry on every
        request so an admin decision applies immediately.
        """
        if not token:
            return None, None

        session = db.query(SeerSession).filter(SeerSession.token == token).first()
        if not session:
            return None, None

        now = datetime.now(timezone.utc)
        if now > _ensure_aware(session.expires_at):
            db.delete(session)
            db.commit()
            return None, None

        seer = session.seer
        if not seer or seer.status != "approved" or seer_is_expired(seer):
            return None, None

        owner = db.query(User).filter(User.id == seer.owner_user_id).first() if seer.owner_user_id else None
        if not owner or owner.is_active is False:
            return None, None

        # Track activity (at most once a minute to avoid write amplification)
        last_seen = _ensure_aware(session.last_seen_at)
        if last_seen is None or (now - last_seen).total_seconds() > 60:
            session.last_seen_at = now
            db.commit()

        return seer, owner

    @staticmethod
    def invalidate_session(db: Session, token: str) -> bool:
        session = db.query(SeerSession).filter(SeerSession.token == token).first()
        if session:
            db.delete(session)
            db.commit()
            return True
        return False

    @staticmethod
    def invalidate_all_sessions(db: Session, seer_id: int) -> int:
        count = db.query(SeerSession).filter(SeerSession.seer_id == seer_id).delete()
        db.commit()
        return count

    @staticmethod
    def log(db: Session, action: str, actor: str, actor_type: str,
            seer: Optional[Seer] = None, owner_user_id: Optional[int] = None,
            details: Optional[Dict[str, Any]] = None, commit: bool = False):
        """Append an audit log entry. Caller commits unless commit=True."""
        entry = SeerAuditLog(
            owner_user_id=owner_user_id if owner_user_id is not None else (seer.owner_user_id if seer else None),
            seer_id=seer.id if seer else None,
            seer_email=seer.email if seer else None,
            actor=(actor or "")[:255] or None,
            actor_type=actor_type,
            action=action,
            details=json.dumps(details, ensure_ascii=False, default=str) if details else None,
            created_at=datetime.now(timezone.utc),
        )
        db.add(entry)
        if commit:
            db.commit()
        return entry


def serialize_seer(seer: Seer, db: Session = None, include_session_count: bool = True) -> Dict[str, Any]:
    """Serialize a seer row for the admin API."""
    data = {
        "id": seer.id,
        "owner_user_id": seer.owner_user_id,
        "email": seer.email,
        "name": seer.name,
        "message": seer.message,
        "status": seer.status,
        "permissions": get_seer_permissions(seer),
        "expires_at": seer.expires_at.isoformat() if seer.expires_at else None,
        "is_expired": seer_is_expired(seer),
        "refusal_reason": seer.refusal_reason,
        "last_login_at": seer.last_login_at.isoformat() if seer.last_login_at else None,
        "login_count": seer.login_count or 0,
        "created_at": seer.created_at.isoformat() if seer.created_at else None,
        "decided_at": seer.decided_at.isoformat() if seer.decided_at else None,
    }
    if db is not None and include_session_count:
        data["active_sessions"] = (
            db.query(SeerSession)
            .filter(SeerSession.seer_id == seer.id,
                    SeerSession.expires_at > datetime.now(timezone.utc))
            .count()
        )
    return data
