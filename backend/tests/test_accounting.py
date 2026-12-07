"""Comptes: the CSV export follows the selected season or month."""
from datetime import date

from fastapi.testclient import TestClient

from ..database import SessionLocal
from ..main import app
from ..models import FddqInvoice, FretInvoice, User
from ..odoo_auth import OdooAuthService


def test_export_by_season_and_month():
    db = SessionLocal()
    user = User(email="compta@example.com", odoo_url="u", odoo_username="compta", odoo_password_encrypted="x")
    db.add(user)
    db.commit()
    uid = user.id
    db.add_all([
        FretInvoice(user_id=uid, invoice_number="F-SEPT", amount=10, status="paid", invoice_date=date(2026, 9, 3)),
        FretInvoice(user_id=uid, invoice_number="F-JAN", amount=20, status="unpaid", invoice_date=date(2027, 1, 8)),
        FretInvoice(user_id=uid, invoice_number="F-AUG-AVANT", amount=30, status="paid", invoice_date=date(2026, 8, 30)),
        FddqInvoice(user_id=uid, invoice_number="D-DEC", amount=5, status="unpaid", invoice_date=date(2026, 12, 1)),
    ])
    db.commit()
    token = OdooAuthService.create_session(db, user)
    db.close()

    client = TestClient(app)
    client.cookies.set("session_token", token)

    season = client.get("/api/accounting/export?type=all&season=2026").text
    assert "F-SEPT" in season and "F-JAN" in season and "D-DEC" in season
    assert "F-AUG-AVANT" not in season

    january = client.get("/api/accounting/export?type=fret&season=2026&month=1")
    assert "F-JAN" in january.text and "F-SEPT" not in january.text
    assert "2027_01" in january.headers["content-disposition"]
