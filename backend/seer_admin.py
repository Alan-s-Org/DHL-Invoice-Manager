"""Administration des observateurs (seers) : demandes d'acces et permissions.

Every endpoint here requires an OWNER session (multi-tenant mode). Seer
sessions are rejected by the auth middleware before reaching this router
(the /api/admin prefix is always denied to seers).

Scoping rule: an owner manages seers whose owner_user_id is theirs, plus
unassigned requests (owner_user_id IS NULL) which any owner may claim by
deciding on them.
"""
import json
import secrets
import logging
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from sqlalchemy import func, or_, desc, asc
from sqlalchemy.orm import Session

from .database import get_db
from .models import User, Seer, SeerSession, SeerAuditLog
from .auth import get_session_token, is_multi_tenant_mode
from .odoo_auth import OdooAuthService
from .seer import (
    SeerAuthService, hash_password, normalize_permissions, merge_permissions,
    get_seer_permissions, seer_is_expired, serialize_seer, permissions_catalog,
    PERMISSION_PRESETS, DEFAULT_PRESET,
)

logger = logging.getLogger("seer-admin")

router = APIRouter(prefix="/api/admin/seers", tags=["admin-seers"])

VALID_STATUSES = {"pending", "approved", "refused", "revoked"}
BULK_ACTIONS = {"approve", "refuse", "revoke", "delete", "set_permissions", "set_expiry"}


# ============== HELPERS ==============

def require_owner(request: Request, db: Session) -> User:
    """Resolve the authenticated OWNER for an admin call (401/403 otherwise)."""
    if not is_multi_tenant_mode():
        raise HTTPException(status_code=400, detail="Administration disponible uniquement en mode multi-comptes")
    token = get_session_token(request)
    user = OdooAuthService.validate_session(db, token) if token else None
    if not user:
        raise HTTPException(status_code=401, detail="Authentication required")
    return user


def _scoped_query(db: Session, owner: User):
    """Seers this owner can manage: theirs + unassigned requests."""
    return db.query(Seer).filter(
        or_(Seer.owner_user_id == owner.id, Seer.owner_user_id.is_(None))
    )


def _get_scoped_seer(db: Session, owner: User, seer_id: int) -> Seer:
    seer = _scoped_query(db, owner).filter(Seer.id == seer_id).first()
    if not seer:
        raise HTTPException(status_code=404, detail="Observateur introuvable")
    return seer


def _parse_expires_at(value):
    """Parse an expiry value: None/'' clears it, date-only means end of day UTC."""
    if value in (None, "", "null"):
        return None
    try:
        raw = str(value).strip()
        if len(raw) == 10:  # YYYY-MM-DD -> fin de journee
            raw += "T23:59:59+00:00"
        dt = datetime.fromisoformat(raw.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt
    except ValueError:
        raise HTTPException(status_code=400, detail=f"Date d'expiration invalide : {value}")


def _resolve_permissions_payload(body: dict):
    """Extract permissions from a payload: explicit matrix or preset name."""
    if "preset" in body and body["preset"]:
        preset = PERMISSION_PRESETS.get(body["preset"])
        if not preset:
            raise HTTPException(status_code=400, detail=f"Preset inconnu : {body['preset']}")
        return normalize_permissions(preset)
    if "permissions" in body and body["permissions"] is not None:
        return normalize_permissions(body["permissions"])
    return None


def _apply_approve(db: Session, owner: User, seer: Seer, permissions=None, expires_at="__keep__"):
    seer.owner_user_id = owner.id  # claim unassigned requests
    seer.status = "approved"
    seer.refusal_reason = None
    seer.decided_at = datetime.now(timezone.utc)
    if permissions is not None:
        seer.permissions = json.dumps(permissions)
    elif not seer.permissions:
        seer.permissions = json.dumps(normalize_permissions(PERMISSION_PRESETS[DEFAULT_PRESET]))
    if expires_at != "__keep__":
        seer.expires_at = expires_at


def _apply_refuse(db: Session, owner: User, seer: Seer, reason=None):
    if seer.owner_user_id is None:
        seer.owner_user_id = owner.id
    seer.status = "refused"
    seer.refusal_reason = (reason or "").strip()[:500] or None
    seer.decided_at = datetime.now(timezone.utc)
    SeerAuthService.invalidate_all_sessions(db, seer.id)


def _apply_revoke(db: Session, owner: User, seer: Seer):
    if seer.owner_user_id is None:
        seer.owner_user_id = owner.id
    seer.status = "revoked"
    seer.decided_at = datetime.now(timezone.utc)
    SeerAuthService.invalidate_all_sessions(db, seer.id)


def _stats(db: Session, owner: User) -> dict:
    rows = (
        _scoped_query(db, owner)
        .with_entities(Seer.status, func.count(Seer.id))
        .group_by(Seer.status)
        .all()
    )
    counts = {status: count for status, count in rows}
    expired = sum(
        1 for s in _scoped_query(db, owner).filter(Seer.status == "approved", Seer.expires_at.isnot(None)).all()
        if seer_is_expired(s)
    )
    return {
        "pending": counts.get("pending", 0),
        "approved": counts.get("approved", 0),
        "refused": counts.get("refused", 0),
        "revoked": counts.get("revoked", 0),
        "expired": expired,
        "total": sum(counts.values()),
    }


# ============== CATALOG / LIST / AUDIT (routes fixes avant /{seer_id}) ==============

@router.get("/permissions-catalog")
def get_permissions_catalog(request: Request, db: Session = Depends(get_db)):
    """Catalogue des sections, actions et presets de permissions."""
    require_owner(request, db)
    return permissions_catalog()


@router.get("")
def list_seers(
    request: Request,
    status: str = Query("all"),
    search: str = Query(None),
    sort: str = Query("created_at"),
    order: str = Query("desc"),
    skip: int = Query(0, ge=0),
    limit: int = Query(100, ge=1, le=500),
    db: Session = Depends(get_db),
):
    """Liste des observateurs avec filtres, tri, pagination et statistiques."""
    owner = require_owner(request, db)
    query = _scoped_query(db, owner)

    if status and status != "all":
        if status == "expired":
            query = query.filter(Seer.status == "approved", Seer.expires_at.isnot(None),
                                 Seer.expires_at < datetime.now(timezone.utc))
        elif status in VALID_STATUSES:
            query = query.filter(Seer.status == status)
        else:
            raise HTTPException(status_code=400, detail=f"Statut inconnu : {status}")

    if search:
        term = search.strip().lower()
        query = query.filter(or_(
            func.lower(Seer.email).contains(term),
            func.lower(Seer.name).contains(term),
        ))

    sort_columns = {
        "created_at": Seer.created_at,
        "decided_at": Seer.decided_at,
        "last_login_at": Seer.last_login_at,
        "email": Seer.email,
        "name": Seer.name,
        "status": Seer.status,
        "expires_at": Seer.expires_at,
    }
    sort_col = sort_columns.get(sort, Seer.created_at)
    query = query.order_by(asc(sort_col) if order == "asc" else desc(sort_col))

    total = query.count()
    items = query.offset(skip).limit(limit).all()

    return {
        "items": [serialize_seer(s, db) for s in items],
        "total": total,
        "skip": skip,
        "limit": limit,
        "stats": _stats(db, owner),
    }


@router.get("/audit")
def list_audit_log(
    request: Request,
    seer_id: int = Query(None),
    action: str = Query(None),
    skip: int = Query(0, ge=0),
    limit: int = Query(50, ge=1, le=200),
    db: Session = Depends(get_db),
):
    """Journal des actions (decisions admin, connexions, modifications)."""
    owner = require_owner(request, db)
    query = db.query(SeerAuditLog).filter(
        or_(SeerAuditLog.owner_user_id == owner.id, SeerAuditLog.owner_user_id.is_(None))
    )
    if seer_id is not None:
        query = query.filter(SeerAuditLog.seer_id == seer_id)
    if action:
        query = query.filter(SeerAuditLog.action == action)

    total = query.count()
    rows = query.order_by(desc(SeerAuditLog.created_at), desc(SeerAuditLog.id)).offset(skip).limit(limit).all()

    def _details(row):
        try:
            return json.loads(row.details) if row.details else None
        except ValueError:
            return {"raw": row.details}

    return {
        "items": [
            {
                "id": r.id,
                "seer_id": r.seer_id,
                "seer_email": r.seer_email,
                "actor": r.actor,
                "actor_type": r.actor_type,
                "action": r.action,
                "details": _details(r),
                "created_at": r.created_at.isoformat() if r.created_at else None,
            }
            for r in rows
        ],
        "total": total,
    }


# ============== BULK ==============

@router.post("/bulk")
async def bulk_action(request: Request, db: Session = Depends(get_db)):
    """Actions groupees sur plusieurs observateurs.

    Body: {
        "ids": [1, 2, ...],
        "action": "approve" | "refuse" | "revoke" | "delete"
                  | "set_permissions" | "set_expiry",
        "permissions": {...} | "preset": "lecture",   (set_permissions / approve)
        "permission_mode": "replace" | "merge" | "remove",  (set_permissions)
        "expires_at": "2026-12-31" | null,            (set_expiry / approve)
        "reason": "..."                               (refuse)
    }
    """
    owner = require_owner(request, db)
    body = await request.json()

    ids = body.get("ids") or []
    action = body.get("action")
    if not isinstance(ids, list) or not ids:
        raise HTTPException(status_code=400, detail="Aucun observateur selectionne")
    if action not in BULK_ACTIONS:
        raise HTTPException(status_code=400, detail=f"Action inconnue : {action}")

    permissions = _resolve_permissions_payload(body)
    permission_mode = body.get("permission_mode", "replace")
    if permission_mode not in ("replace", "merge", "remove"):
        raise HTTPException(status_code=400, detail=f"Mode de permissions inconnu : {permission_mode}")
    if action == "set_permissions" and permissions is None:
        raise HTTPException(status_code=400, detail="Permissions requises pour cette action")

    has_expiry = "expires_at" in body
    expires_at = _parse_expires_at(body.get("expires_at")) if has_expiry else None
    if action == "set_expiry" and not has_expiry:
        raise HTTPException(status_code=400, detail="Champ expires_at requis pour cette action")

    reason = body.get("reason")

    results = []
    for seer_id in ids:
        try:
            seer = _scoped_query(db, owner).filter(Seer.id == seer_id).first()
            if not seer:
                results.append({"id": seer_id, "success": False, "error": "Introuvable"})
                continue

            details = {"bulk": True}
            if action == "approve":
                _apply_approve(db, owner, seer, permissions,
                               expires_at if has_expiry else "__keep__")
                log_action = "approved"
                details["permissions"] = get_seer_permissions(seer)
            elif action == "refuse":
                _apply_refuse(db, owner, seer, reason)
                log_action = "refused"
                if reason:
                    details["reason"] = reason
            elif action == "revoke":
                _apply_revoke(db, owner, seer)
                log_action = "revoked"
            elif action == "delete":
                SeerAuthService.log(db, "deleted", actor=owner.email, actor_type="admin",
                                    seer=seer, owner_user_id=owner.id, details={"bulk": True})
                db.delete(seer)
                results.append({"id": seer_id, "success": True})
                continue
            elif action == "set_permissions":
                new_perms = merge_permissions(get_seer_permissions(seer), permissions, permission_mode)
                seer.permissions = json.dumps(new_perms)
                log_action = "permissions_updated"
                details.update({"mode": permission_mode, "permissions": new_perms})
            elif action == "set_expiry":
                seer.expires_at = expires_at
                log_action = "expiry_updated"
                details["expires_at"] = expires_at.isoformat() if expires_at else None

            SeerAuthService.log(db, log_action, actor=owner.email, actor_type="admin",
                                seer=seer, owner_user_id=owner.id, details=details)
            results.append({"id": seer_id, "success": True})
        except HTTPException:
            raise
        except Exception as e:
            logger.error(f"[SEER-ADMIN] Bulk {action} failed for seer {seer_id}: {e}")
            results.append({"id": seer_id, "success": False, "error": str(e)})

    db.commit()
    succeeded = sum(1 for r in results if r["success"])
    logger.info(f"[SEER-ADMIN] Bulk {action} by {owner.email}: {succeeded}/{len(ids)} ok")
    return {
        "success": True,
        "action": action,
        "processed": len(results),
        "succeeded": succeeded,
        "failed": len(results) - succeeded,
        "results": results,
        "stats": _stats(db, owner),
    }


# ============== CREATE (invitation directe) ==============

@router.post("")
async def create_seer(request: Request, db: Session = Depends(get_db)):
    """Creer directement un observateur approuve (sans demande prealable).

    Si aucun mot de passe n'est fourni, un mot de passe est genere et renvoye
    UNE SEULE FOIS dans la reponse.
    """
    owner = require_owner(request, db)
    body = await request.json()

    name = (body.get("name") or "").strip()[:200]
    email = (body.get("email") or "").strip().lower()
    password = body.get("password") or ""
    generated_password = None

    if not name:
        raise HTTPException(status_code=400, detail="Le nom est requis")
    if not email or "@" not in email:
        raise HTTPException(status_code=400, detail="Adresse email invalide")
    if db.query(User).filter(func.lower(User.email) == email).first():
        raise HTTPException(status_code=400, detail="Un compte proprietaire existe deja avec cet email")
    if SeerAuthService.find_by_email(db, email):
        raise HTTPException(status_code=400, detail="Un observateur existe deja avec cet email")

    if not password:
        generated_password = secrets.token_urlsafe(9)
        password = generated_password
    elif len(password) < 8:
        raise HTTPException(status_code=400, detail="Le mot de passe doit contenir au moins 8 caracteres")

    permissions = _resolve_permissions_payload(body) or normalize_permissions(PERMISSION_PRESETS[DEFAULT_PRESET])
    expires_at = _parse_expires_at(body.get("expires_at")) if "expires_at" in body else None

    seer = Seer(
        owner_user_id=owner.id,
        email=email,
        name=name,
        password_hash=hash_password(password),
        message=None,
        status="approved",
        permissions=json.dumps(permissions),
        expires_at=expires_at,
        created_at=datetime.now(timezone.utc),
        decided_at=datetime.now(timezone.utc),
    )
    db.add(seer)
    db.flush()
    SeerAuthService.log(db, "created_by_admin", actor=owner.email, actor_type="admin",
                        seer=seer, owner_user_id=owner.id,
                        details={"permissions": permissions,
                                 "expires_at": expires_at.isoformat() if expires_at else None})
    db.commit()
    logger.info(f"[SEER-ADMIN] {owner.email} created seer {email}")

    result = {"success": True, "seer": serialize_seer(seer, db)}
    if generated_password:
        result["generated_password"] = generated_password
    return result


# ============== DETAIL / DECISIONS / EDITION ==============

@router.get("/{seer_id}")
def get_seer(seer_id: int, request: Request, db: Session = Depends(get_db)):
    """Fiche detaillee d'un observateur (sessions actives + dernier journal)."""
    owner = require_owner(request, db)
    seer = _get_scoped_seer(db, owner, seer_id)

    sessions = (
        db.query(SeerSession)
        .filter(SeerSession.seer_id == seer.id,
                SeerSession.expires_at > datetime.now(timezone.utc))
        .order_by(desc(SeerSession.created_at))
        .all()
    )
    audit = (
        db.query(SeerAuditLog)
        .filter(SeerAuditLog.seer_id == seer.id)
        .order_by(desc(SeerAuditLog.created_at), desc(SeerAuditLog.id))
        .limit(20)
        .all()
    )
    return {
        "seer": serialize_seer(seer, db),
        "sessions": [
            {
                "id": s.id,
                "created_at": s.created_at.isoformat() if s.created_at else None,
                "last_seen_at": s.last_seen_at.isoformat() if s.last_seen_at else None,
                "expires_at": s.expires_at.isoformat() if s.expires_at else None,
                "ip_address": s.ip_address,
                "user_agent": s.user_agent,
            }
            for s in sessions
        ],
        "audit": [
            {
                "id": a.id,
                "actor": a.actor,
                "actor_type": a.actor_type,
                "action": a.action,
                "details": json.loads(a.details) if a.details else None,
                "created_at": a.created_at.isoformat() if a.created_at else None,
            }
            for a in audit
        ],
    }


@router.post("/{seer_id}/approve")
async def approve_seer(seer_id: int, request: Request, db: Session = Depends(get_db)):
    """Approuver une demande (ou re-approuver un acces refuse/revoque).

    Body optionnel: {"permissions": {...} | "preset": "...", "expires_at": "..."}
    """
    owner = require_owner(request, db)
    seer = _get_scoped_seer(db, owner, seer_id)
    body = await request.json() if int(request.headers.get("content-length") or 0) > 0 else {}

    permissions = _resolve_permissions_payload(body)
    expires_at = _parse_expires_at(body.get("expires_at")) if "expires_at" in body else "__keep__"

    _apply_approve(db, owner, seer, permissions, expires_at)
    SeerAuthService.log(db, "approved", actor=owner.email, actor_type="admin",
                        seer=seer, owner_user_id=owner.id,
                        details={"permissions": get_seer_permissions(seer),
                                 "expires_at": seer.expires_at.isoformat() if seer.expires_at else None})
    db.commit()
    logger.info(f"[SEER-ADMIN] {owner.email} approved {seer.email}")
    return {"success": True, "seer": serialize_seer(seer, db)}


@router.post("/{seer_id}/refuse")
async def refuse_seer(seer_id: int, request: Request, db: Session = Depends(get_db)):
    """Refuser une demande (avec motif optionnel). Body: {"reason": "..."}"""
    owner = require_owner(request, db)
    seer = _get_scoped_seer(db, owner, seer_id)
    body = await request.json() if int(request.headers.get("content-length") or 0) > 0 else {}

    reason = body.get("reason")
    _apply_refuse(db, owner, seer, reason)
    SeerAuthService.log(db, "refused", actor=owner.email, actor_type="admin",
                        seer=seer, owner_user_id=owner.id,
                        details={"reason": reason} if reason else None)
    db.commit()
    logger.info(f"[SEER-ADMIN] {owner.email} refused {seer.email}")
    return {"success": True, "seer": serialize_seer(seer, db)}


@router.post("/{seer_id}/revoke")
def revoke_seer(seer_id: int, request: Request, db: Session = Depends(get_db)):
    """Revoquer un acces actif (sessions fermees immediatement)."""
    owner = require_owner(request, db)
    seer = _get_scoped_seer(db, owner, seer_id)

    _apply_revoke(db, owner, seer)
    SeerAuthService.log(db, "revoked", actor=owner.email, actor_type="admin",
                        seer=seer, owner_user_id=owner.id)
    db.commit()
    logger.info(f"[SEER-ADMIN] {owner.email} revoked {seer.email}")
    return {"success": True, "seer": serialize_seer(seer, db)}


@router.patch("/{seer_id}")
async def update_seer(seer_id: int, request: Request, db: Session = Depends(get_db)):
    """Modifier un observateur : nom, email, permissions, expiration,
    mot de passe (reinitialisation) ou statut.

    Body (tous champs optionnels): {
        "name": "...", "email": "...",
        "permissions": {...} | "preset": "...",
        "expires_at": "2026-12-31" | null,
        "password": "nouveau mot de passe",   (ferme les sessions)
        "status": "approved" | "refused" | "revoked"
    }
    """
    owner = require_owner(request, db)
    seer = _get_scoped_seer(db, owner, seer_id)
    body = await request.json()

    changes = {}

    if "name" in body:
        name = (body.get("name") or "").strip()[:200]
        if not name:
            raise HTTPException(status_code=400, detail="Le nom ne peut pas etre vide")
        if name != seer.name:
            changes["name"] = {"from": seer.name, "to": name}
            seer.name = name

    if "email" in body:
        email = (body.get("email") or "").strip().lower()
        if not email or "@" not in email:
            raise HTTPException(status_code=400, detail="Adresse email invalide")
        if email != (seer.email or "").lower():
            if db.query(User).filter(func.lower(User.email) == email).first():
                raise HTTPException(status_code=400, detail="Un compte proprietaire existe deja avec cet email")
            other = SeerAuthService.find_by_email(db, email)
            if other and other.id != seer.id:
                raise HTTPException(status_code=400, detail="Un observateur existe deja avec cet email")
            changes["email"] = {"from": seer.email, "to": email}
            seer.email = email

    permissions = _resolve_permissions_payload(body)
    if permissions is not None:
        changes["permissions"] = permissions
        seer.permissions = json.dumps(permissions)

    if "expires_at" in body:
        expires_at = _parse_expires_at(body.get("expires_at"))
        changes["expires_at"] = expires_at.isoformat() if expires_at else None
        seer.expires_at = expires_at

    if body.get("password"):
        password = body["password"]
        if len(password) < 8:
            raise HTTPException(status_code=400, detail="Le mot de passe doit contenir au moins 8 caracteres")
        seer.password_hash = hash_password(password)
        closed = SeerAuthService.invalidate_all_sessions(db, seer.id)
        changes["password_reset"] = True
        changes["sessions_closed"] = closed

    if "status" in body:
        status = body.get("status")
        if status not in VALID_STATUSES:
            raise HTTPException(status_code=400, detail=f"Statut invalide : {status}")
        if status != seer.status:
            changes["status"] = {"from": seer.status, "to": status}
            if status == "approved":
                _apply_approve(db, owner, seer)
            elif status == "refused":
                _apply_refuse(db, owner, seer)
            elif status == "revoked":
                _apply_revoke(db, owner, seer)
            else:  # pending : remettre en attente
                seer.status = "pending"
                seer.decided_at = None
                SeerAuthService.invalidate_all_sessions(db, seer.id)

    if not changes:
        return {"success": True, "seer": serialize_seer(seer, db), "unchanged": True}

    SeerAuthService.log(db, "updated", actor=owner.email, actor_type="admin",
                        seer=seer, owner_user_id=owner.id, details=changes)
    db.commit()
    logger.info(f"[SEER-ADMIN] {owner.email} updated {seer.email}: {list(changes.keys())}")
    return {"success": True, "seer": serialize_seer(seer, db)}


@router.delete("/{seer_id}")
def delete_seer(seer_id: int, request: Request, db: Session = Depends(get_db)):
    """Supprimer definitivement un observateur (sessions comprises)."""
    owner = require_owner(request, db)
    seer = _get_scoped_seer(db, owner, seer_id)

    SeerAuthService.log(db, "deleted", actor=owner.email, actor_type="admin",
                        seer=seer, owner_user_id=owner.id,
                        details={"status": seer.status})
    email = seer.email
    db.delete(seer)  # cascade: seer_sessions
    db.commit()
    logger.info(f"[SEER-ADMIN] {owner.email} deleted seer {email}")
    return {"success": True}


# ============== SESSIONS ==============

@router.get("/{seer_id}/sessions")
def list_seer_sessions(seer_id: int, request: Request, db: Session = Depends(get_db)):
    """Sessions actives d'un observateur."""
    owner = require_owner(request, db)
    seer = _get_scoped_seer(db, owner, seer_id)
    sessions = (
        db.query(SeerSession)
        .filter(SeerSession.seer_id == seer.id,
                SeerSession.expires_at > datetime.now(timezone.utc))
        .order_by(desc(SeerSession.created_at))
        .all()
    )
    return {
        "items": [
            {
                "id": s.id,
                "created_at": s.created_at.isoformat() if s.created_at else None,
                "last_seen_at": s.last_seen_at.isoformat() if s.last_seen_at else None,
                "expires_at": s.expires_at.isoformat() if s.expires_at else None,
                "ip_address": s.ip_address,
                "user_agent": s.user_agent,
            }
            for s in sessions
        ]
    }


@router.delete("/{seer_id}/sessions")
def revoke_all_seer_sessions(seer_id: int, request: Request, db: Session = Depends(get_db)):
    """Fermer toutes les sessions d'un observateur (deconnexion forcee)."""
    owner = require_owner(request, db)
    seer = _get_scoped_seer(db, owner, seer_id)
    count = SeerAuthService.invalidate_all_sessions(db, seer.id)
    SeerAuthService.log(db, "sessions_revoked", actor=owner.email, actor_type="admin",
                        seer=seer, owner_user_id=owner.id, details={"count": count}, commit=True)
    logger.info(f"[SEER-ADMIN] {owner.email} closed {count} session(s) of {seer.email}")
    return {"success": True, "closed": count}


@router.delete("/{seer_id}/sessions/{session_id}")
def revoke_seer_session(seer_id: int, session_id: int, request: Request, db: Session = Depends(get_db)):
    """Fermer une session precise d'un observateur."""
    owner = require_owner(request, db)
    seer = _get_scoped_seer(db, owner, seer_id)
    session = db.query(SeerSession).filter(
        SeerSession.id == session_id, SeerSession.seer_id == seer.id
    ).first()
    if not session:
        raise HTTPException(status_code=404, detail="Session introuvable")
    db.delete(session)
    SeerAuthService.log(db, "session_revoked", actor=owner.email, actor_type="admin",
                        seer=seer, owner_user_id=owner.id, details={"session_id": session_id})
    db.commit()
    return {"success": True}
