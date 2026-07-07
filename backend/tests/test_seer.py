"""End-to-end tests for the seer (observateur) request / admin flow.

Covers the full lifecycle: public request -> pending login block -> admin
approval with permissions -> scoped access enforcement -> modification,
password reset, revoke, bulk operations, expiry, delete and audit trail.
"""
import os
import tempfile

# Must be set BEFORE importing backend.main (engine binds at import time)
_TMPDIR = tempfile.mkdtemp(prefix="seer-test-")
os.environ["DATABASE_URL"] = f"sqlite:///{_TMPDIR}/test_seer.db"
os.environ["APP_PASSWORD"] = ""  # multi-tenant mode
os.environ["PDF_STORAGE_PATH"] = f"{_TMPDIR}/pdfs"

import secrets
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient

from backend.main import app
from backend.database import SessionLocal
from backend.models import User, UserSession, Seer

client = TestClient(app)

OWNER_TOKEN = secrets.token_urlsafe(32)
SEER_EMAIL = "viewer@example.com"
SEER_PASSWORD = "secret-1234"

# Shared state between ordered tests
ctx = {}


@pytest.fixture(scope="module", autouse=True)
def owner():
    """Create an owner user + session directly in DB (no Odoo round-trip)."""
    db = SessionLocal()
    user = User(
        email="owner@example.com",
        odoo_url="https://odoo.example.com",
        odoo_username="owner@example.com",
        odoo_password_encrypted="x",
        display_name="Owner",
        is_active=True,
    )
    db.add(user)
    db.commit()
    db.refresh(user)
    db.add(UserSession(
        user_id=user.id,
        token=OWNER_TOKEN,
        expires_at=datetime.now(timezone.utc) + timedelta(days=30),
    ))
    db.commit()
    ctx["owner_id"] = user.id
    db.close()
    yield ctx["owner_id"]


def as_owner(method, path, **kwargs):
    headers = kwargs.pop("headers", {})
    headers["Authorization"] = f"Bearer {OWNER_TOKEN}"
    return getattr(client, method)(path, headers=headers, **kwargs)


def as_seer(method, path, token=None, **kwargs):
    headers = kwargs.pop("headers", {})
    headers["Authorization"] = f"Bearer {token or ctx['seer_token']}"
    return getattr(client, method)(path, headers=headers, **kwargs)


def login(email, password):
    resp = client.post("/api/auth/login", json={
        "odoo_url": "https://odoo.example.com",
        "username": email,
        "password": password,
    })
    client.cookies.clear()  # keep identities explicit via Bearer headers
    return resp


# ---------- Request submission ----------

def test_submit_request():
    resp = client.post("/api/auth/seer-request", json={
        "name": "Jean Viewer",
        "email": SEER_EMAIL,
        "password": SEER_PASSWORD,
        "message": "Je veux suivre les factures",
    })
    assert resp.status_code == 200, resp.text
    assert resp.json()["status"] == "pending"


def test_submit_request_validation():
    # Email invalide
    resp = client.post("/api/auth/seer-request", json={
        "name": "X", "email": "not-an-email", "password": "12345678"})
    assert resp.status_code == 400
    # Mot de passe trop court
    resp = client.post("/api/auth/seer-request", json={
        "name": "X", "email": "x@example.com", "password": "short"})
    assert resp.status_code == 400
    # Doublon en attente
    resp = client.post("/api/auth/seer-request", json={
        "name": "Jean", "email": SEER_EMAIL, "password": "12345678"})
    assert resp.status_code == 400
    assert "attente" in resp.json()["detail"].lower()


def test_login_blocked_while_pending():
    resp = login(SEER_EMAIL, SEER_PASSWORD)
    assert resp.status_code == 403
    assert "attente" in resp.json()["detail"].lower()


# ---------- Admin: list + approve ----------

def test_admin_requires_auth():
    assert client.get("/api/admin/seers").status_code == 401


def test_admin_list_shows_pending_request():
    resp = as_owner("get", "/api/admin/seers")
    assert resp.status_code == 200, resp.text
    data = resp.json()
    assert data["stats"]["pending"] == 1
    assert data["total"] == 1
    item = data["items"][0]
    assert item["email"] == SEER_EMAIL
    assert item["owner_user_id"] is None  # not yet claimed
    ctx["seer_id"] = item["id"]


def test_permissions_catalog():
    resp = as_owner("get", "/api/admin/seers/permissions-catalog")
    assert resp.status_code == 200
    data = resp.json()
    assert any(s["key"] == "invoices" for s in data["sections"])
    assert "comptable" in data["presets"]


def test_approve_with_preset():
    resp = as_owner("post", f"/api/admin/seers/{ctx['seer_id']}/approve",
                    json={"preset": "comptable"})
    assert resp.status_code == 200, resp.text
    seer = resp.json()["seer"]
    assert seer["status"] == "approved"
    assert seer["owner_user_id"] == ctx["owner_id"]  # claimed on approval
    assert seer["permissions"]["sections"] == ["dashboard", "invoices", "accounting"]
    assert seer["permissions"]["actions"] == ["view_pdf", "export"]


# ---------- Seer login + enforcement ----------

def test_seer_login_and_status():
    resp = login(SEER_EMAIL, SEER_PASSWORD)
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["is_seer"] is True
    assert body["user"]["email"] == "owner@example.com"
    ctx["seer_token"] = body["token"]

    status = as_seer("get", "/api/auth/status")
    assert status.status_code == 200
    data = status.json()
    assert data["authenticated"] is True
    assert data["is_seer"] is True
    assert data["user"]["email"] == "owner@example.com"
    assert "invoices" in data["seer"]["permissions"]["sections"]


def test_seer_wrong_password():
    resp = login(SEER_EMAIL, "wrong-password")
    assert resp.status_code == 401


def test_seer_route_enforcement():
    # Sections accordees
    assert as_seer("get", "/api/stats").status_code == 200
    assert as_seer("get", "/api/invoices/fret").status_code == 200
    assert as_seer("get", "/api/notes/fret/1").status_code == 200  # lecture notes = invoices
    # Sections refusees
    assert as_seer("get", "/api/tracking").status_code == 403
    assert as_seer("get", "/api/v2/shipments").status_code == 403
    # Actions refusees
    assert as_seer("post", "/api/invoices/fret/1/payment-url", json={}).status_code == 403
    assert as_seer("post", "/api/notes/fret/1", json={"content": "x"}).status_code == 403
    assert as_seer("patch", "/api/invoices/fddq/1", json={}).status_code == 403
    assert as_seer("post", "/api/sync", json={}).status_code == 403
    # Administration : toujours refusee aux seers
    resp = as_seer("get", "/api/admin/seers")
    assert resp.status_code == 403
    assert "observateur" in resp.json()["detail"]
    # Route inconnue : refus par defaut
    assert as_seer("post", "/api/invoices/deduplicate").status_code == 403


def test_admin_modify_permissions_applies_immediately():
    resp = as_owner("patch", f"/api/admin/seers/{ctx['seer_id']}",
                    json={"permissions": {"sections": ["dashboard"], "actions": []}})
    assert resp.status_code == 200, resp.text
    assert as_seer("get", "/api/stats").status_code == 200
    assert as_seer("get", "/api/invoices/fret").status_code == 403  # retire a l'instant


def test_admin_edit_name_email():
    resp = as_owner("patch", f"/api/admin/seers/{ctx['seer_id']}",
                    json={"name": "Jean V.", "email": "viewer2@example.com"})
    assert resp.status_code == 200, resp.text
    assert resp.json()["seer"]["email"] == "viewer2@example.com"
    # L'ancien email ne se connecte plus, le nouveau oui
    assert login(SEER_EMAIL, SEER_PASSWORD).status_code == 401
    assert login("viewer2@example.com", SEER_PASSWORD).status_code == 200
    ctx["seer_email"] = "viewer2@example.com"


def test_password_reset_closes_sessions():
    resp = as_owner("patch", f"/api/admin/seers/{ctx['seer_id']}",
                    json={"password": "new-password-99"})
    assert resp.status_code == 200, resp.text
    # Ancien token invalide immediatement
    assert as_seer("get", "/api/stats").status_code == 401
    # Ancien mot de passe refuse, nouveau accepte
    assert login(ctx["seer_email"], SEER_PASSWORD).status_code == 401
    resp = login(ctx["seer_email"], "new-password-99")
    assert resp.status_code == 200
    ctx["seer_token"] = resp.json()["token"]
    ctx["seer_password"] = "new-password-99"


def test_admin_sessions_listing_and_revoke():
    resp = as_owner("get", f"/api/admin/seers/{ctx['seer_id']}/sessions")
    assert resp.status_code == 200
    assert len(resp.json()["items"]) == 1
    resp = as_owner("delete", f"/api/admin/seers/{ctx['seer_id']}/sessions")
    assert resp.status_code == 200
    assert resp.json()["closed"] == 1
    assert as_seer("get", "/api/stats").status_code == 401
    # Reconnexion pour la suite
    ctx["seer_token"] = login(ctx["seer_email"], ctx["seer_password"]).json()["token"]


def test_revoke_and_reapprove():
    resp = as_owner("post", f"/api/admin/seers/{ctx['seer_id']}/revoke")
    assert resp.status_code == 200
    assert as_seer("get", "/api/stats").status_code == 401  # session fermee
    resp = login(ctx["seer_email"], ctx["seer_password"])
    assert resp.status_code == 403
    assert "revoqu" in resp.json()["detail"].lower()
    # Re-approbation
    resp = as_owner("post", f"/api/admin/seers/{ctx['seer_id']}/approve", json={})
    assert resp.status_code == 200
    assert login(ctx["seer_email"], ctx["seer_password"]).status_code == 200


def test_expiry_blocks_login():
    resp = as_owner("patch", f"/api/admin/seers/{ctx['seer_id']}",
                    json={"expires_at": "2020-01-01"})
    assert resp.status_code == 200
    assert resp.json()["seer"]["is_expired"] is True
    resp = login(ctx["seer_email"], ctx["seer_password"])
    assert resp.status_code == 403
    assert "expir" in resp.json()["detail"].lower()
    # Lever l'expiration
    resp = as_owner("patch", f"/api/admin/seers/{ctx['seer_id']}",
                    json={"expires_at": None})
    assert resp.status_code == 200
    assert login(ctx["seer_email"], ctx["seer_password"]).status_code == 200


# ---------- Invitation directe + operations groupees ----------

def test_admin_direct_invite():
    resp = as_owner("post", "/api/admin/seers", json={
        "name": "Compta Externe", "email": "compta@example.com", "preset": "lecture"})
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["seer"]["status"] == "approved"
    assert body.get("generated_password")  # genere car non fourni
    ctx["invited_id"] = body["seer"]["id"]
    # Le mot de passe genere fonctionne
    assert login("compta@example.com", body["generated_password"]).status_code == 200


def test_bulk_set_permissions_merge():
    resp = client.post("/api/auth/seer-request", json={
        "name": "Troisieme", "email": "third@example.com", "password": "12345678x"})
    assert resp.status_code == 200
    listing = as_owner("get", "/api/admin/seers", params={"status": "pending"}).json()
    third_id = listing["items"][0]["id"]
    ctx["third_id"] = third_id

    ids = [ctx["seer_id"], ctx["invited_id"]]
    resp = as_owner("post", "/api/admin/seers/bulk", json={
        "ids": ids,
        "action": "set_permissions",
        "permissions": {"sections": ["tracking"], "actions": ["manage_tracking"]},
        "permission_mode": "merge",
    })
    assert resp.status_code == 200, resp.text
    assert resp.json()["succeeded"] == 2
    for sid in ids:
        seer = as_owner("get", f"/api/admin/seers/{sid}").json()["seer"]
        assert "tracking" in seer["permissions"]["sections"]
        assert "manage_tracking" in seer["permissions"]["actions"]


def test_bulk_remove_permissions():
    resp = as_owner("post", "/api/admin/seers/bulk", json={
        "ids": [ctx["seer_id"]],
        "action": "set_permissions",
        "permissions": {"sections": ["tracking"], "actions": ["manage_tracking"]},
        "permission_mode": "remove",
    })
    assert resp.status_code == 200
    seer = as_owner("get", f"/api/admin/seers/{ctx['seer_id']}").json()["seer"]
    assert "tracking" not in seer["permissions"]["sections"]


def test_bulk_refuse_with_reason():
    resp = as_owner("post", "/api/admin/seers/bulk", json={
        "ids": [ctx["third_id"]], "action": "refuse", "reason": "Inconnu"})
    assert resp.status_code == 200
    seer = as_owner("get", f"/api/admin/seers/{ctx['third_id']}").json()["seer"]
    assert seer["status"] == "refused"
    assert seer["refusal_reason"] == "Inconnu"
    resp = login("third@example.com", "12345678x")
    assert resp.status_code == 403
    assert "refus" in resp.json()["detail"].lower()


def test_rate_limit_hits_and_reset():
    # Le 6e envoi depuis la meme IP dans l'heure est bloque
    resp = client.post("/api/auth/seer-request", json={
        "name": "Spam", "email": "spam@example.com", "password": "12345678x"})
    assert resp.status_code == 429
    # Reinitialisation pour la suite des tests
    from backend.main import _seer_request_hits
    _seer_request_hits.clear()


def test_refused_can_resubmit():
    resp = client.post("/api/auth/seer-request", json={
        "name": "Troisieme", "email": "third@example.com", "password": "12345678x"})
    assert resp.status_code == 200
    seer = as_owner("get", f"/api/admin/seers/{ctx['third_id']}").json()["seer"]
    assert seer["status"] == "pending"


def test_bulk_set_expiry_and_delete():
    resp = as_owner("post", "/api/admin/seers/bulk", json={
        "ids": [ctx["invited_id"]], "action": "set_expiry", "expires_at": "2030-06-30"})
    assert resp.status_code == 200
    seer = as_owner("get", f"/api/admin/seers/{ctx['invited_id']}").json()["seer"]
    assert seer["expires_at"].startswith("2030-06-30")

    resp = as_owner("post", "/api/admin/seers/bulk", json={
        "ids": [ctx["invited_id"], ctx["third_id"]], "action": "delete"})
    assert resp.status_code == 200
    assert resp.json()["succeeded"] == 2
    assert as_owner("get", f"/api/admin/seers/{ctx['invited_id']}").status_code == 404


def test_filters_and_search():
    resp = as_owner("get", "/api/admin/seers", params={"search": "Jean"})
    assert resp.status_code == 200
    assert resp.json()["total"] == 1
    resp = as_owner("get", "/api/admin/seers", params={"status": "approved"})
    assert all(i["status"] == "approved" for i in resp.json()["items"])


def test_delete_single():
    resp = as_owner("delete", f"/api/admin/seers/{ctx['seer_id']}")
    assert resp.status_code == 200
    # Login impossible une fois supprime
    assert login(ctx["seer_email"], ctx["seer_password"]).status_code == 401


def test_audit_log():
    resp = as_owner("get", "/api/admin/seers/audit", params={"limit": 200})
    assert resp.status_code == 200
    actions = {item["action"] for item in resp.json()["items"]}
    for expected in ("request_submitted", "approved", "login", "permissions_updated",
                     "refused", "revoked", "deleted", "updated", "created_by_admin"):
        assert expected in actions, f"action manquante au journal: {expected}"


def test_owner_status_not_seer():
    resp = as_owner("get", "/api/auth/status")
    assert resp.status_code == 200
    data = resp.json()
    assert data["authenticated"] is True
    assert data["is_seer"] is False
