"""Accueil "À faire": totals computed server-side over every open invoice."""
from datetime import date, timedelta

from fastapi.testclient import TestClient

from ..database import SessionLocal
from ..main import app
from ..models import FddqInvoice, FretInvoice, InvoiceMatch, Shipment, TrackedShipment, User
from ..odoo_auth import OdooAuthService


def test_home_summary():
    today = date.today()
    db = SessionLocal()
    user = User(email="home@example.com", odoo_url="u", odoo_username="home", odoo_password_encrypted="x")
    db.add(user)
    db.commit()
    uid = user.id

    late = FretInvoice(user_id=uid, invoice_number="DHL25-LATE", amount=642.30, status="unpaid",
                       due_date=today - timedelta(days=12), shipment_count=3)
    soon = FretInvoice(user_id=uid, invoice_number="DHL25-SOON", amount=100, status="unpaid",
                       due_date=today + timedelta(days=3))
    later = FretInvoice(user_id=uid, invoice_number="DHL25-LATER", amount=50, status="unpaid",
                        due_date=today + timedelta(days=30))
    paid = FretInvoice(user_id=uid, invoice_number="DHL25-PAID", amount=999, status="paid",
                       due_date=today - timedelta(days=40))
    credit = FretInvoice(user_id=uid, invoice_number="RDHL-1", amount=20, status="unpaid",
                         due_date=today - timedelta(days=5))
    orphan = FddqInvoice(user_id=uid, invoice_number="FDDQ-ORPH", awb_number="2566927860", amount=220,
                         status="unpaid", due_date=today + timedelta(days=5))
    standalone = FddqInvoice(user_id=uid, invoice_number="FDDQ-SEULE", amount=10, status="paid",
                             standalone=True)
    matched = FddqInvoice(user_id=uid, invoice_number="FDDQ-OK", amount=30, status="paid")
    db.add_all([late, soon, later, paid, credit, orphan, standalone, matched])
    db.flush()
    db.add(InvoiceMatch(fret_invoice_id=late.id, fddq_invoice_id=matched.id, awb_number="1"))
    db.add_all([
        TrackedShipment(user_id=uid, awb_number="7367301734", shipment_type="incoming",
                        tracking_status="in_transit", tracking_status_detail="Customs status updated",
                        is_active=True),
        TrackedShipment(user_id=uid, awb_number="1111111111", shipment_type="incoming",
                        tracking_status="in_transit", tracking_status_detail="Departed facility",
                        is_active=True),
        TrackedShipment(user_id=uid, awb_number="2222222222", shipment_type="outgoing",
                        tracking_status="delivered", is_active=True),
    ])
    db.commit()
    token = OdooAuthService.create_session(db, user)
    db.close()

    c = TestClient(app)
    c.cookies.set("session_token", token)
    home = c.get("/api/home").json()

    assert home["to_pay"] == {"amount": 1012.3, "count": 4}
    assert home["overdue"] == {"amount": 642.3, "count": 1, "oldest_days": 12}
    assert home["due_soon"]["count"] == 2 and home["due_soon"]["amount"] == 320.0

    kinds = [(t["kind"], t.get("invoice_number") or t.get("awb_number")) for t in home["todo"]]
    assert kinds == [("overdue", "DHL25-LATE"), ("orphan", "FDDQ-ORPH"), ("customs", "7367301734"),
                     ("receipt", "2222222222")]
    # every parcel on its way is listed, the one held in customs flagged on step 3
    road = {p["awb_number"]: (p["step"], p["blocked"]) for p in home["in_transit"]}
    assert road == {"7367301734": (3, True), "1111111111": (2, False)}


def test_invoice_list_status_tabs():
    db = SessionLocal()
    user = db.query(User).filter(User.email == "home@example.com").one()
    token = OdooAuthService.create_session(db, user)
    db.close()
    c = TestClient(app)
    c.cookies.set("session_token", token)

    def numbers(status):
        return sorted(i["invoice_number"] for i in c.get(f"/api/v2/invoices/all?status={status}").json()["invoices"])

    assert numbers("overdue") == ["DHL25-LATE"]
    assert numbers("due_soon") == ["DHL25-SOON", "FDDQ-ORPH"]

    # Invoices to pay come nearest due date first, those without one last
    rows = c.get("/api/v2/invoices/all?status=unpaid").json()["invoices"]
    dues = [i["due_date"] for i in rows]
    dated = [d for d in dues if d]
    assert dated == sorted(dated) and dues[:len(dated)] == dated


def test_invoice_list_counts_and_totals():
    db = SessionLocal()
    user = db.query(User).filter(User.email == "home@example.com").one()
    token = OdooAuthService.create_session(db, user)
    db.close()
    c = TestClient(app)
    c.cookies.set("session_token", token)

    data = c.get("/api/v2/invoices/all?status=unpaid&limit=1").json()
    # Counts per tab ignore the status filter; totals cover every row, not the page
    assert data["status_counts"] == {"unpaid": 5, "overdue": 1, "due_soon": 2, "paid": 3, "all": 8}
    assert data["total"] == 5 and len(data["invoices"]) == 1
    assert data["totals"]["unpaid"] == 1032.3
    assert data["flag_counts"] == {"orphan": 1, "standalone": 1}

    orphans = c.get("/api/v2/invoices/all?flag=orphan").json()["invoices"]
    assert [i["invoice_number"] for i in orphans] == ["FDDQ-ORPH"]


def test_global_search():
    db = SessionLocal()
    user = db.query(User).filter(User.email == "home@example.com").one()
    db.add_all([
        # Read from a DHL invoice only, no tracking entry
        Shipment(user_id=user.id, awb_number="5550001111", direction="outgoing",
                 consignee_name="Boutique Gustavia"),
        # Same AWB as a tracked parcel: listed once
        Shipment(user_id=user.id, awb_number="7367301734", direction="incoming", shipper_name="Fournisseur"),
    ])
    db.commit()
    token = OdooAuthService.create_session(db, user)
    db.close()
    c = TestClient(app)
    c.cookies.set("session_token", token)

    assert c.get("/api/search?q=D").json()["invoices"] == []  # too short
    by_name = c.get("/api/search?q=gustavia").json()["parcels"]
    assert [(p["source"], p["awb_number"], p["shipment_type"], p["label"]) for p in by_name] == [
        ("shipment", "5550001111", "outgoing", "Boutique Gustavia")]
    assert c.get("/api/search?q=gustavia").json()["clients"] == [{"name": "Boutique Gustavia", "count": 1}]
    found = c.get("/api/search?q=fddq-orph").json()
    assert [(i["type"], i["invoice_number"]) for i in found["invoices"]] == [("fddq", "FDDQ-ORPH")]
    by_awb = c.get("/api/search?q=2566927").json()
    assert [i["invoice_number"] for i in by_awb["invoices"]] == ["FDDQ-ORPH"]
    parcels = c.get("/api/search?q=73673").json()["parcels"]
    assert [(p["source"], p["awb_number"]) for p in parcels] == [("tracking", "7367301734")]
    assert parcels[0]["detail"] == "Customs status updated"


def test_parcels_views():
    db = SessionLocal()
    user = db.query(User).filter(User.email == "home@example.com").one()
    token = OdooAuthService.create_session(db, user)
    db.close()
    c = TestClient(app)
    c.cookies.set("session_token", token)

    active = c.get("/api/parcels").json()
    assert active["counts"] == {"active": 2, "delivered": 1}
    # the parcel held in customs comes first, flagged and on step 3
    first = active["items"][0]
    assert (first["awb_number"], first["blocked"], first["step"]) == ("7367301734", True, 3)
    assert active["items"][1]["step"] == 2

    delivered = c.get("/api/parcels?view=delivered").json()["items"]
    assert [(p["awb_number"], p["step"]) for p in delivered] == [("2222222222", 4)]

    groups = c.get("/api/parcels?view=clients").json()["groups"]
    assert sum(g["count"] for g in groups) == 3
    assert c.get("/api/parcels?search=7367").json()["counts"] == {"active": 1, "delivered": 0}


def test_parcels_limits(monkeypatch):
    from datetime import datetime
    from ..routers import parcels as parcels_router

    db = SessionLocal()
    user = db.query(User).filter(User.email == "home@example.com").one()
    # Newer than every other parcel, not blocked
    db.add(TrackedShipment(user_id=user.id, awb_number="3333333333", shipment_type="incoming",
                           tracking_status="in_transit", is_active=True,
                           created_at=datetime(2099, 1, 1)))
    db.commit()
    token = OdooAuthService.create_session(db, user)
    db.close()
    c = TestClient(app)
    c.cookies.set("session_token", token)

    # The blocked parcel is chosen before the limit, not cut off by a newer one
    assert [p["awb_number"] for p in c.get("/api/parcels?limit=1").json()["items"]] == ["7367301734"]

    # Client totals cover every parcel even when the list under it is capped
    monkeypatch.setattr(parcels_router, "PER_CLIENT", 1)
    group = c.get("/api/parcels?view=clients").json()["groups"][0]
    assert (group["name"], group["count"], len(group["parcels"])) == ("Sans client", 4, 1)
