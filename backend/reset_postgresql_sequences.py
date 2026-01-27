#!/usr/bin/env python3
"""
Reset all PostgreSQL sequences after pgloader migration.

pgloader migrates data but doesn't update PostgreSQL sequences,
causing "duplicate key value violates unique constraint" errors.

Usage:
  python reset_postgresql_sequences.py

Requires DATABASE_URL environment variable to be set.
"""
import os
import sys
from pathlib import Path
from sqlalchemy import create_engine, text
from dotenv import load_dotenv

load_dotenv()

DATABASE_URL = os.getenv("DATABASE_URL", "")
POSTGRES_SCHEMA = os.getenv("POSTGRES_SCHEMA", "public")

# All tables with auto-increment id columns
TABLES_WITH_SEQUENCES = [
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


def reset_sequences():
    """Reset all PostgreSQL sequences to match max id values."""
    if not DATABASE_URL:
        print("ERROR: DATABASE_URL not set")
        sys.exit(1)

    if not DATABASE_URL.startswith("postgresql"):
        print("ERROR: This script is for PostgreSQL only")
        sys.exit(1)

    print(f"=== Reset PostgreSQL Sequences ===")
    print(f"Schema: {POSTGRES_SCHEMA}")
    print()

    engine = create_engine(DATABASE_URL)

    with engine.connect() as conn:
        # Set the search path
        conn.execute(text(f"SET search_path TO {POSTGRES_SCHEMA}, public"))

        for table_name in TABLES_WITH_SEQUENCES:
            try:
                # Check if table exists
                result = conn.execute(text(
                    f"SELECT EXISTS (SELECT 1 FROM information_schema.tables "
                    f"WHERE table_schema = '{POSTGRES_SCHEMA}' AND table_name = '{table_name}')"
                ))
                exists = result.scalar()

                if not exists:
                    print(f"  SKIP {table_name} (not found)")
                    continue

                # Get max id
                result = conn.execute(text(f"SELECT MAX(id) FROM {table_name}"))
                max_id = result.scalar()

                if max_id is None:
                    print(f"  SKIP {table_name} (empty)")
                    continue

                # Find the sequence name - try common patterns
                sequence_name = None

                # Try schema-qualified sequence name
                for seq_pattern in [
                    f"{POSTGRES_SCHEMA}.{table_name}_id_seq",
                    f"{table_name}_id_seq",
                ]:
                    try:
                        result = conn.execute(text(
                            f"SELECT last_value FROM {seq_pattern}"
                        ))
                        current_val = result.scalar()
                        sequence_name = seq_pattern
                        break
                    except Exception:
                        continue

                if not sequence_name:
                    # Try using pg_get_serial_sequence
                    try:
                        result = conn.execute(text(
                            f"SELECT pg_get_serial_sequence('{POSTGRES_SCHEMA}.{table_name}', 'id')"
                        ))
                        sequence_name = result.scalar()
                    except Exception:
                        pass

                if not sequence_name:
                    print(f"  WARN {table_name}: no sequence found")
                    continue

                # Get current sequence value
                try:
                    result = conn.execute(text(f"SELECT last_value FROM {sequence_name}"))
                    current_val = result.scalar()
                except Exception:
                    current_val = 0

                new_val = max_id + 1

                if current_val >= new_val:
                    print(f"  OK   {table_name}: sequence={current_val}, max_id={max_id} (no change needed)")
                else:
                    # Reset sequence
                    conn.execute(text(f"SELECT setval('{sequence_name}', {max_id}, true)"))
                    conn.commit()
                    print(f"  FIX  {table_name}: {current_val} -> {new_val} (max_id={max_id})")

            except Exception as e:
                print(f"  ERR  {table_name}: {e}")

    print()
    print("=== Sequence reset complete ===")


if __name__ == "__main__":
    reset_sequences()
