"""Colis by AWB: FRET and DDQ matched per envoi, and what is still awaited."""
from datetime import date, timedelta

from fastapi.testclient import TestClient

from ..database import SessionLocal
from ..main import app
from ..models import FddqInvoice, FretInvoice, Shipment, ShipmentCost, TrackedShipment, User
from ..odoo_auth import OdooAuthService


def _client(db, user):
    token = OdooAuthService.create_session(db, user)
    c = TestClient(app)
    c.cookies.set("session_token", token)
    return c


def test_envois_match_fret_and_ddq_per_awb():
    today = date.today()
    db = SessionLocal()
    user = User(email="envois@example.com", odoo_url="u", odoo_username="envois", odoo_password_encrypted="x")
    other = User(email="autre@example.com", odoo_url="u", odoo_username="autre", odoo_password_encrypted="x")
    db.add_all([user, other])
    db.commit()
    uid = user.id

    fret = FretInvoice(user_id=uid, invoice_number="DHL26-11-142", amount=176.18, status="paid",
                       invoice_date=today - timedelta(days=10))
    ddq = FddqInvoice(user_id=uid, invoice_number="FDDQ26-13714", awb_number="1000000001", amount=12.62,
                      status="unpaid", invoice_date=today - timedelta(days=3))
    db.add_all([fret, ddq])
    db.flush()

    def shipment(awb, direction="incoming", **kw):
        s = Shipment(user_id=uid, awb_number=awb, direction=direction, shipment_date=today - timedelta(days=12), **kw)
        db.add(s)
        db.flush()
        return s

    def cost(s, kind, number, days_ago, status="unpaid"):
        db.add(ShipmentCost(shipment_id=s.id, cost_type=kind, invoice_number=number, amount_eur=50,
                            invoice_date=today - timedelta(days=days_ago), status=status))

    complete = shipment("1000000001", shipper_name="Fournisseur A")
    cost(complete, "fret", "DHL26-11-142", 10, "paid")
    cost(complete, "fddq", "FDDQ26-13714", 3, "unpaid")
    ddq.status = "paid"  # paid since the last sync: the invoice wins over the cost snapshot
    ddq_first = shipment("1000000002", shipper_name="Fournisseur B")
    cost(ddq_first, "fddq", "FDDQ26-20000", 5)
    fret_recent = shipment("1000000003", shipper_name="Fournisseur C")
    cost(fret_recent, "fret", "DHL26-11-200", 20)
    fret_old = shipment("1000000004", shipper_name="Fournisseur D")
    cost(fret_old, "fret", "DHL26-07-001", 120, "paid")
    outgoing = shipment("1000000005", direction="outgoing", consignee_name="Client Lemaire")
    cost(outgoing, "fret", "DHL26-11-300", 8)
    ddq_seule = shipment("1000000006", is_ddq_only=True)
    cost(ddq_seule, "fddq", "FDDQ26-30000", 4)

    db.add_all([
        # Followed by hand, no invoice yet
        TrackedShipment(user_id=uid, awb_number="2000000001", shipment_type="incoming", label="Écrans",
                        tracking_status="in_transit", is_active=True),
        # Same AWB as an invoiced envoi, already delivered: merged into it
        TrackedShipment(user_id=uid, awb_number="1000000001", shipment_type="incoming", label="Commande A",
                        tracking_status="delivered", is_active=True),
        # Another user's data stays invisible
        Shipment(user_id=other.id, awb_number="9999999999", direction="incoming"),
    ])
    db.commit()
    c = _client(db, user)
    db.close()

    active = c.get("/api/envois").json()
    assert active["counts"] == {"active": 1, "delivered": 6, "pending": 2}
    (parcel,) = active["items"]
    assert parcel["awb_number"] == "2000000001"
    assert parcel["match"] == {"fret": "waiting", "ddq": "waiting", "pending": False}

    by_awb = {e["awb_number"]: e for e in c.get("/api/envois?view=delivered").json()["items"]}
    assert "9999999999" not in by_awb
    a = by_awb["1000000001"]
    assert a["name"] == "Commande A" and a["tracking"]["delivered"] is True
    assert [x["invoice_number"] for x in a["fret"]] == ["DHL26-11-142"]
    assert a["fret"][0]["id"] is not None and a["ddq"][0]["id"] is not None
    assert a["ddq"][0]["status"] == "paid"
    assert a["match"] == {"fret": "present", "ddq": "present", "pending": False}
    assert by_awb["1000000002"]["match"] == {"fret": "waiting", "ddq": "present", "pending": True}
    assert by_awb["1000000003"]["match"] == {"fret": "present", "ddq": "waiting", "pending": True}
    assert by_awb["1000000004"]["match"] == {"fret": "present", "ddq": "none", "pending": False}
    assert by_awb["1000000005"]["match"] == {"fret": "present", "ddq": "none", "pending": False}
    assert by_awb["1000000005"]["name"] == "Client Lemaire"
    assert by_awb["1000000006"]["match"] == {"fret": "none", "ddq": "present", "pending": False}

    pending = c.get("/api/envois?view=pending").json()["items"]
    assert sorted(e["awb_number"] for e in pending) == ["1000000002", "1000000003"]

    found = c.get("/api/envois?view=delivered&search=fddq26-137").json()["items"]
    assert [e["awb_number"] for e in found] == ["1000000001"]
    assert c.get("/api/envois?view=delivered&direction=outgoing").json()["total"] == 1
    assert c.get("/api/envois?view=delivered&limit=240").status_code == 200  # "Afficher plus" past 200

    assert c.get("/api/envois/1000000002").json()["ddq"][0]["invoice_number"] == "FDDQ26-20000"
    assert c.get("/api/envois/9999999999").status_code == 404

    fret_id = c.get("/api/envois/1000000001").json()["fret"][0]["id"]
    linked = c.get(f"/api/envois/by-invoice/fret/{fret_id}").json()
    assert [e["awb_number"] for e in linked["envois"]] == ["1000000001"]
    assert linked["envois"][0]["ddq"][0]["invoice_number"] == "FDDQ26-13714"
    ddq_id = c.get("/api/envois/1000000001").json()["ddq"][0]["id"]
    assert [e["awb_number"] for e in c.get(f"/api/envois/by-invoice/fddq/{ddq_id}").json()["envois"]] == ["1000000001"]
    assert c.get("/api/envois/by-invoice/fret/999999").status_code == 404
    assert c.get("/api/envois/by-invoice/autre/1").status_code == 404


def test_envois_by_client_groups_client_shipments():
    today = date.today()
    db = SessionLocal()
    user = User(email="clients@example.com", odoo_url="u", odoo_username="clients", odoo_password_encrypted="x")
    db.add(user)
    db.commit()
    uid = user.id

    def shipment(awb, client, days, costs, quote=None, direction="outgoing"):
        s = Shipment(user_id=uid, awb_number=awb, direction=direction, consignee_name=client,
                     shipper_name=client, shipment_date=today - timedelta(days=days), quote_amount_usd=quote)
        db.add(s)
        db.flush()
        for kind, number, amount, status in costs:
            db.add(ShipmentCost(shipment_id=s.id, cost_type=kind, invoice_number=number, amount_eur=amount,
                                invoice_date=today - timedelta(days=days), status=status))

    shipment("3000000001", "Lemaire", 4, [("fret", "DHL-A", 61.2, "unpaid")], quote=85)
    shipment("3000000002", "Lemaire", 18, [("fret", "DHL-B", 32, "paid")], quote=40)
    shipment("3000000003", "Villa Corail", 9, [("fret", "DHL-C", 148.6, "paid"), ("fddq", "FDDQ-C", 22.5, "unpaid")])
    shipment("3000000004", "Fournisseur", 2, [("fret", "DHL-D", 10, "unpaid")], direction="incoming")
    db.add(TrackedShipment(user_id=uid, awb_number="3000000001", shipment_type="outgoing",
                           tracking_status="in_transit", is_active=True, quote_amount_usd=85))
    db.commit()
    c = _client(db, user)
    db.close()

    data = c.get("/api/envois/clients").json()
    # Receptions stay out: this view is about what clients are billed for
    assert data["summary"] == {"clients": 2, "envois": 3, "quote_usd": 125.0,
                               "billed_eur": 264.3, "to_pay_eur": 83.7}
    lemaire = data["groups"][0]
    assert lemaire["name"] == "Lemaire" and lemaire["count"] == 2
    assert [(r["awb_number"], r["status"]) for r in lemaire["envois"]] == [
        ("3000000001", "in_transit"), ("3000000002", "paid")]
    corail = data["groups"][1]["envois"][0]
    assert (corail["fret_eur"], corail["ddq_eur"], corail["status"]) == (148.6, 22.5, "unpaid")

    assert [g["name"] for g in c.get("/api/envois/clients?search=corail").json()["groups"]] == ["Villa Corail"]
