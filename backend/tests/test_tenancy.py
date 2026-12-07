"""
Security tests: login against the server's Odoo only, and per-user isolation.
Run with: pytest backend/tests/test_tenancy.py -v
"""
import os

from datetime import date
from unittest.mock import AsyncMock, patch

import pytest
from fastapi.testclient import TestClient

from ..database import SessionLocal
from ..main import app
from ..models import (
    FddqInvoice, FretDocument, FretInvoice, InvoiceNote, Shipment, ShipmentNote, User,
)
from ..odoo_auth import OdooAuthService
from ..tenancy import adopt_unowned_rows, set_tenant


def _user(db, email):
    user = User(email=email, odoo_url="https://dhl.antelopesbh.fr", odoo_username=email,
                odoo_password_encrypted="x")
    db.add(user)
    db.commit()
    return user


@pytest.fixture(scope="module")
def world():
    db = SessionLocal()
    alan = _user(db, "alan@example.com")
    other = _user(db, "other@example.com")
    data = {}
    for owner, tag in ((alan, "A"), (other, "B")):
        fret = FretInvoice(user_id=owner.id, invoice_number=f"DHL25-{tag}", amount=100,
                           status="unpaid", invoice_date=date(2026, 11, 1))
        fddq = FddqInvoice(user_id=owner.id, invoice_number=f"FDDQ-{tag}", amount=50,
                           status="unpaid", invoice_date=date(2026, 11, 2), awb_number=f"111{tag}")
        ship = Shipment(user_id=owner.id, awb_number=f"999{tag}", direction="incoming")
        db.add_all([fret, fddq, ship])
        db.flush()
        doc = FretDocument(fret_invoice_id=fret.id, document_type="OB", document_name=f"ob-{tag}.pdf")
        note = InvoiceNote(invoice_type="fret", invoice_id=fret.id, content=f"note {tag}")
        snote = ShipmentNote(shipment_id=ship.id, content=f"snote {tag}")
        db.add_all([doc, note, snote])
        db.commit()
        token = OdooAuthService.create_session(db, owner)
        data[tag] = dict(user_id=owner.id, fret=fret.id, fddq=fddq.id, ship=ship.id,
                         doc=doc.id, note=note.id, snote=snote.id, token=token)
    db.close()
    return data


def client_for(token):
    c = TestClient(app)
    c.cookies.set("session_token", token)
    return c


def test_lists_only_show_own_invoices(world):
    c = client_for(world["A"]["token"])
    numbers = [i["invoice_number"] for i in c.get("/api/v2/invoices/all").json()["invoices"]]
    assert "DHL25-A" in numbers and "FDDQ-A" in numbers
    assert "DHL25-B" not in numbers and "FDDQ-B" not in numbers

    fret = c.get("/api/invoices/fret").json()
    assert [i["invoice_number"] for i in fret["invoices"]] == ["DHL25-A"]


def test_stats_count_only_own_rows(world):
    stats = client_for(world["A"]["token"]).get("/api/stats").json()
    assert stats["total_fret"] == 1
    assert stats["total_fddq"] == 1
    assert stats["total_fret_amount"] == 100
    assert stats["total_fddq_amount"] == 50


def test_cannot_open_another_users_rows_by_id(world):
    c = client_for(world["A"]["token"])
    b = world["B"]
    assert c.get(f"/api/invoices/fddq/{b['fddq']}").status_code == 404
    assert c.get(f"/api/v2/shipments/{b['ship']}").status_code == 404
    assert c.get(f"/api/pdf/document/{b['doc']}").status_code == 404
    assert c.get(f"/api/notes/fret/{b['fret']}").json()["notes"] == []
    assert c.delete(f"/api/notes/{b['note']}").status_code == 404
    assert c.delete(f"/api/v2/shipments/{b['ship']}/notes/{b['snote']}").status_code == 404

    db = SessionLocal()
    assert db.get(InvoiceNote, b["note"]) is not None
    assert db.get(ShipmentNote, b["snote"]) is not None
    db.close()


def test_rows_created_in_a_request_belong_to_the_user(world):
    db = SessionLocal()
    set_tenant(db, world["A"]["user_id"])
    db.add(Shipment(awb_number="5550001"))
    db.commit()
    assert db.query(Shipment).filter(Shipment.awb_number == "5550001").one().user_id == world["A"]["user_id"]
    db.close()


def test_unscoped_session_sees_everything(world):
    db = SessionLocal()
    numbers = {n for (n,) in db.query(FretInvoice.invoice_number)}
    assert {"DHL25-A", "DHL25-B"} <= numbers
    db.close()


def test_admin_and_stream_routes_require_login():
    c = TestClient(app)
    assert c.post("/api/tracking/assign-user", json={}).status_code == 401
    assert c.post("/api/tracking/reparse-receipts").status_code == 401
    assert c.get("/api/reparse-stream/fret").status_code == 401
    assert c.get("/api/sync/events").status_code == 401


def test_login_ignores_client_odoo_url(world):
    fake = AsyncMock(return_value=(False, "Identifiants invalides", None))
    with patch.object(OdooAuthService, "validate_odoo_credentials", fake):
        r = TestClient(app).post("/api/auth/login", json={
            "odoo_url": "https://evil.example.com", "username": "x", "password": "y"})
    assert r.status_code == 401
    assert fake.call_args.args[0] == "https://dhl.antelopesbh.fr"


def test_login_allow_list(world, monkeypatch):
    monkeypatch.setenv("ALLOWED_LOGINS", "alan@example.com")
    fake = AsyncMock(return_value=(True, None, {"name": "Intrus"}))
    with patch.object(OdooAuthService, "validate_odoo_credentials", fake):
        r = TestClient(app).post("/api/auth/login", json={"username": "intrus@example.com", "password": "y"})
    assert r.status_code == 403
    fake.assert_not_called()


def test_adopt_unowned_rows_single_user(tmp_path):
    # Runs against the shared DB: two users exist, so nothing is adopted
    # without LEGACY_DATA_OWNER_EMAIL.
    db = SessionLocal()
    db.add(FretInvoice(invoice_number="DHL25-OLD", amount=1))
    db.commit()
    assert adopt_unowned_rows(db) == {}
    os.environ["LEGACY_DATA_OWNER_EMAIL"] = "alan@example.com"
    try:
        assert adopt_unowned_rows(db) == {"fret_invoices": 1}
    finally:
        del os.environ["LEGACY_DATA_OWNER_EMAIL"]
    owner = db.query(User).filter(User.email == "alan@example.com").one()
    assert db.query(FretInvoice).filter(FretInvoice.invoice_number == "DHL25-OLD").one().user_id == owner.id
    db.close()


SMOKE_SKIP = {"/api/sync/events", "/api/exchange-rate", "/api/webhooks/ship24/config",
              "/api/tracking/api-usage", "/api/push/vapid-public-key"}


def test_scoped_get_routes_do_not_crash(world):
    """The automatic user filter must not break any query shape."""
    c = client_for(world["A"]["token"])
    errors = []
    for route in app.routes:
        path = getattr(route, "path", "")
        if "GET" not in getattr(route, "methods", set()) or not path.startswith("/api/"):
            continue
        if "{" in path or path in SMOKE_SKIP:
            continue
        r = c.get(path)
        if r.status_code >= 500:
            errors.append((path, r.status_code, r.text[:200]))
    assert errors == []


def test_login_email_field_cannot_take_over_another_account(world, monkeypatch):
    # Codex review on PR 21: with valid Odoo credentials of their own, a user
    # sent someone else's email and got that person's session.
    fake = AsyncMock(return_value=(True, None, {"name": "Other"}))
    with patch.object(OdooAuthService, "validate_odoo_credentials", fake):
        r = TestClient(app).post("/api/auth/login", json={
            "username": "other@example.com", "password": "y", "email": "alan@example.com"})
    assert r.status_code == 200
    assert r.json()["user"]["email"] == "other@example.com"

    monkeypatch.setenv("ALLOWED_LOGINS", "alan@example.com")
    with patch.object(OdooAuthService, "validate_odoo_credentials", fake):
        r = TestClient(app).post("/api/auth/login", json={
            "username": "intrus@example.com", "password": "y", "email": "alan@example.com"})
    assert r.status_code == 403


def test_child_rows_follow_each_user_not_the_first_one(world):
    """Child tables (documents, notes, matches...) are filtered through their
    parent. SQLAlchemy caches those criteria: each user must still get their
    own rows, whichever user queried first in this process."""
    from ..models import InvoiceNote as Note
    for tag in ("A", "B", "A", "B"):
        db = SessionLocal()
        set_tenant(db, world[tag]["user_id"])
        assert [d.id for d in db.query(FretDocument).all()] == [world[tag]["doc"]]
        assert [n.id for n in db.query(Note).all()] == [world[tag]["note"]]
        assert [n.id for n in db.query(ShipmentNote).all()] == [world[tag]["snote"]]
        db.close()
