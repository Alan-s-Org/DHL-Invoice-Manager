"""Factures: a FRET and its DDQ are linked by AWB, with or without tracking."""
from fastapi.testclient import TestClient

from ..database import SessionLocal
from ..main import app
from ..models import AwbEntry, FddqInvoice, FretDocument, FretInvoice, User
from ..odoo_auth import OdooAuthService


def _user(db, name):
    user = User(email=f"{name}@example.com", odoo_url="u", odoo_username=name, odoo_password_encrypted="x")
    db.add(user)
    db.commit()
    return user


def test_fret_and_ddq_grouped_by_awb_without_tracking():
    db = SessionLocal()
    user = _user(db, "links")
    other = _user(db, "links-other")

    fret = FretInvoice(user_id=user.id, invoice_number="DHL26-100", amount=300, status="unpaid")
    db.add(fret)
    db.flush()
    doc = FretDocument(fret_invoice_id=fret.id, document_name="OB.pdf", document_type="OB")
    db.add(doc)
    db.flush()
    db.add_all([
        AwbEntry(fret_document_id=doc.id, awb_number="1234567890"),
        AwbEntry(fret_document_id=doc.id, awb_number="5555555555"),
    ])
    ddq = FddqInvoice(user_id=user.id, invoice_number="FDDQ-A", awb_number="1234567890",
                      amount=42, status="unpaid")
    orphan = FddqInvoice(user_id=user.id, invoice_number="FDDQ-B", awb_number="9999999999",
                         amount=7, status="unpaid")
    # Same AWB in someone else's account must not join this user's FRET
    foreign = FddqInvoice(user_id=other.id, invoice_number="FDDQ-X", awb_number="5555555555",
                          amount=1, status="unpaid")
    db.add_all([ddq, orphan, foreign])
    db.commit()
    token = OdooAuthService.create_session(db, user)
    db.close()

    c = TestClient(app)
    c.cookies.set("session_token", token)
    res = c.get("/api/v2/invoices/all").json()
    by_number = {i["invoice_number"]: i for i in res["invoices"]}

    assert "FDDQ-X" not in by_number
    assert [d["invoice_number"] for d in by_number["DHL26-100"]["linked_ddq"]] == ["FDDQ-A"]
    assert by_number["DHL26-100"]["linked_ddq"][0]["awb_number"] == "1234567890"
    assert [f["invoice_number"] for f in by_number["FDDQ-A"]["linked_fret"]] == ["DHL26-100"]
    assert by_number["FDDQ-A"]["is_orphan"] is False
    assert by_number["FDDQ-B"]["is_orphan"] is True
    assert by_number["FDDQ-B"]["linked_fret"] == []
    assert res["flag_counts"]["orphan"] == 1

    todo = c.get("/api/home").json()["todo"]
    assert [t["invoice_number"] for t in todo if t["kind"] == "orphan"] == ["FDDQ-B"]

    # Colis: the envoi of that AWB holds both invoices, with no tracking and no shipment row
    envoi = c.get("/api/envois/1234567890").json()
    assert [f["invoice_number"] for f in envoi["fret"]] == ["DHL26-100"]
    assert [d["invoice_number"] for d in envoi["ddq"]] == ["FDDQ-A"]
    assert c.get("/api/envois/5555555555").json()["ddq"] == []


def test_invoice_only_envoi_amount_and_standalone_flag():
    from ..models import TrackedShipment

    db = SessionLocal()
    user = _user(db, "links-envoi")
    fret = FretInvoice(user_id=user.id, invoice_number="DHL26-200", amount=100, status="unpaid",
                       exchange_rate=0.5)
    db.add(fret)
    db.flush()
    doc = FretDocument(fret_invoice_id=fret.id, document_name="OB2.pdf", document_type="OB")
    db.add(doc)
    db.flush()
    # EUR amount not stored: converted with the invoice's rate
    db.add(AwbEntry(fret_document_id=doc.id, awb_number="2000000001", total_amount=80))
    # A tracked AWB (no shipment row) whose DDQ was marked "DDQ seule"
    db.add(TrackedShipment(user_id=user.id, awb_number="2000000002", shipment_type="incoming",
                           tracking_status="delivered", is_active=True))
    db.add(FddqInvoice(user_id=user.id, invoice_number="FDDQ-SEULE-2", awb_number="2000000002",
                       amount=12, status="unpaid", standalone=True))
    db.commit()
    token = OdooAuthService.create_session(db, user)
    db.close()

    c = TestClient(app)
    c.cookies.set("session_token", token)
    assert c.get("/api/envois/2000000001").json()["fret"][0]["amount_eur"] == 40.0
    tracked = c.get("/api/envois/2000000002").json()
    assert tracked["ddq_only"] is True
    assert tracked["match"]["fret"] == "none"
