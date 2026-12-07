"""
Migration script to add new columns:
- shipments.quote_amount_usd
- tracked_shipments.receipt_pdf_path

Run this script once after updating the code.
"""
import os
import sys

# Add parent to path
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))

from sqlalchemy import text
from backend.database import engine, SessionLocal


def migrate():
    """Add new columns if they don't exist."""
    db = SessionLocal()

    try:
        # Check and add quote_amount_usd to shipments
        try:
            db.execute(text("SELECT quote_amount_usd FROM shipments LIMIT 1"))
            print("Column shipments.quote_amount_usd already exists")
        except Exception:
            print("Adding column shipments.quote_amount_usd...")
            db.execute(text("ALTER TABLE shipments ADD COLUMN quote_amount_usd DECIMAL(10,2)"))
            db.commit()
            print("Added shipments.quote_amount_usd")

        # Check and add receipt_pdf_path to tracked_shipments
        try:
            db.execute(text("SELECT receipt_pdf_path FROM tracked_shipments LIMIT 1"))
            print("Column tracked_shipments.receipt_pdf_path already exists")
        except Exception:
            print("Adding column tracked_shipments.receipt_pdf_path...")
            db.execute(text("ALTER TABLE tracked_shipments ADD COLUMN receipt_pdf_path VARCHAR(500)"))
            db.commit()
            print("Added tracked_shipments.receipt_pdf_path")

        print("\nMigration completed successfully!")

    except Exception as e:
        print(f"Migration error: {e}")
        db.rollback()
        raise
    finally:
        db.close()


if __name__ == "__main__":
    migrate()
