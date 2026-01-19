#!/usr/bin/env python3
"""
Migration script: SQLite to MariaDB

Usage:
  python migrate_sqlite_to_mariadb.py

Requires environment variables:
  - DATABASE_URL: MariaDB connection string
  - SQLITE_PATH: Path to SQLite database (default: ./data/invoices.db)
"""
import os
import sys
from pathlib import Path
from sqlalchemy import create_engine, text, inspect
from sqlalchemy.orm import sessionmaker

# Add parent to path for imports
sys.path.insert(0, str(Path(__file__).parent.parent))

SQLITE_PATH = os.getenv("SQLITE_PATH", "./data/invoices.db")
MARIADB_URL = os.getenv("DATABASE_URL", "")

# Tables to migrate (in order to respect foreign keys)
TABLES_ORDER = [
    "users",
    "user_sessions",
    "fret_invoices",
    "fret_documents",
    "awb_entries",
    "fddq_invoices",
    "fddq_documents",
    "invoice_matches",
    "sync_logs",
    "payment_proofs",
    "invoice_notes",
    "shipments",
    "shipment_costs",
    "shipment_notes",
    "sync_tasks",
    "app_settings",
    "parsing_errors",
    "tracked_shipments",
    "tracking_events",
    "push_subscriptions",
]


def migrate():
    if not MARIADB_URL:
        print("ERROR: DATABASE_URL not set")
        sys.exit(1)

    if not Path(SQLITE_PATH).exists():
        print(f"ERROR: SQLite database not found at {SQLITE_PATH}")
        sys.exit(1)

    print(f"=== Migration SQLite -> MariaDB ===")
    print(f"Source: {SQLITE_PATH}")
    print(f"Target: {MARIADB_URL.split('@')[1] if '@' in MARIADB_URL else MARIADB_URL}")
    print()

    # Connect to both databases
    sqlite_engine = create_engine(f"sqlite:///{SQLITE_PATH}")
    mariadb_engine = create_engine(MARIADB_URL)

    sqlite_session = sessionmaker(bind=sqlite_engine)()
    mariadb_session = sessionmaker(bind=mariadb_engine)()

    # Get SQLite tables
    sqlite_inspector = inspect(sqlite_engine)
    sqlite_tables = set(sqlite_inspector.get_table_names())

    # Get MariaDB tables
    mariadb_inspector = inspect(mariadb_engine)
    mariadb_tables = set(mariadb_inspector.get_table_names())

    print(f"SQLite tables: {len(sqlite_tables)}")
    print(f"MariaDB tables: {len(mariadb_tables)}")
    print()

    if not mariadb_tables:
        print("ERROR: MariaDB has no tables. Start the app first to create tables.")
        sys.exit(1)

    # Disable foreign key checks for migration
    mariadb_session.execute(text("SET FOREIGN_KEY_CHECKS = 0"))

    total_migrated = 0

    for table_name in TABLES_ORDER:
        if table_name not in sqlite_tables:
            continue
        if table_name not in mariadb_tables:
            print(f"  SKIP {table_name} (not in MariaDB)")
            continue

        # Count rows in SQLite
        result = sqlite_session.execute(text(f"SELECT COUNT(*) FROM {table_name}"))
        count = result.scalar()

        if count == 0:
            print(f"  SKIP {table_name} (empty)")
            continue

        print(f"  Migrating {table_name}: {count} rows...", end=" ")

        try:
            # Clear target table
            mariadb_session.execute(text(f"DELETE FROM {table_name}"))

            # Get column names from SQLite
            columns_result = sqlite_session.execute(text(f"PRAGMA table_info({table_name})"))
            columns = [row[1] for row in columns_result]

            # Read all data from SQLite
            data = sqlite_session.execute(text(f"SELECT * FROM {table_name}")).fetchall()

            # Insert into MariaDB
            if data:
                placeholders = ", ".join([f":{col}" for col in columns])
                insert_sql = f"INSERT INTO {table_name} ({', '.join(columns)}) VALUES ({placeholders})"

                for row in data:
                    row_dict = dict(zip(columns, row))
                    # Handle None values and convert types if needed
                    for key, value in row_dict.items():
                        if value == "":
                            row_dict[key] = None
                    mariadb_session.execute(text(insert_sql), row_dict)

            mariadb_session.commit()
            print(f"OK")
            total_migrated += count

        except Exception as e:
            print(f"ERROR: {e}")
            mariadb_session.rollback()

    # Re-enable foreign key checks
    mariadb_session.execute(text("SET FOREIGN_KEY_CHECKS = 1"))
    mariadb_session.commit()

    print()
    print(f"=== Migration complete: {total_migrated} rows migrated ===")

    sqlite_session.close()
    mariadb_session.close()


if __name__ == "__main__":
    migrate()
