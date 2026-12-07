#!/usr/bin/env python3
"""
Migration script to add access_token column to fret_invoices and fddq_invoices tables.
Run this script to add the new column for Odoo payment URL support.
"""
import os
import sys
from sqlalchemy import create_engine, text

# Get database URL from environment
DATABASE_URL = os.getenv("DATABASE_URL", "sqlite:///./data/invoices.db")

def migrate():
    """Add access_token column to invoice tables."""
    engine = create_engine(DATABASE_URL)

    with engine.connect() as conn:
        # Check if column already exists in fret_invoices
        try:
            result = conn.execute(text("SELECT access_token FROM fret_invoices LIMIT 1"))
            print("Column access_token already exists in fret_invoices")
        except Exception:
            print("Adding access_token column to fret_invoices...")
            conn.execute(text("ALTER TABLE fret_invoices ADD COLUMN access_token VARCHAR(100)"))
            conn.commit()
            print("Done")

        # Check if column already exists in fddq_invoices
        try:
            result = conn.execute(text("SELECT access_token FROM fddq_invoices LIMIT 1"))
            print("Column access_token already exists in fddq_invoices")
        except Exception:
            print("Adding access_token column to fddq_invoices...")
            conn.execute(text("ALTER TABLE fddq_invoices ADD COLUMN access_token VARCHAR(100)"))
            conn.commit()
            print("Done")

    print("\nMigration complete!")
    print("Note: Re-sync your invoices to populate the access_token field.")

if __name__ == "__main__":
    migrate()
