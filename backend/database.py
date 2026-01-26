"""Database configuration and session management."""
import os
from pathlib import Path
from sqlalchemy import create_engine, event
from sqlalchemy.orm import sessionmaker, declarative_base
from sqlalchemy.pool import QueuePool
from dotenv import load_dotenv

load_dotenv()

DATABASE_URL = os.getenv("DATABASE_URL", "sqlite:///./data/invoices.db")

# Determine database type
is_sqlite = DATABASE_URL.startswith("sqlite:")
is_mysql = DATABASE_URL.startswith("mysql")
is_postgresql = DATABASE_URL.startswith("postgresql")

# Ensure data directory exists for SQLite
if is_sqlite:
    db_path = DATABASE_URL.replace("sqlite:///", "")
    if db_path.startswith("/"):
        db_dir = Path(db_path).parent
    else:
        db_dir = Path(db_path).parent
    db_dir.mkdir(parents=True, exist_ok=True)

# Also ensure PDF storage directory exists
pdf_storage = Path(os.getenv("PDF_STORAGE_PATH", "./data/pdfs"))
pdf_storage.mkdir(parents=True, exist_ok=True)

# Create engine with appropriate settings
if is_sqlite:
    engine = create_engine(
        DATABASE_URL,
        connect_args={"check_same_thread": False}
    )
# Get PostgreSQL schema from environment (default: public)
POSTGRES_SCHEMA = os.getenv("POSTGRES_SCHEMA", "public")

if is_postgresql:
    # PostgreSQL settings
    engine = create_engine(
        DATABASE_URL,
        poolclass=QueuePool,
        pool_size=10,
        max_overflow=20,
        pool_pre_ping=True,  # Verify connections before using
        pool_recycle=3600,   # Recycle connections after 1 hour
    )

    # Set search_path for PostgreSQL connections
    @event.listens_for(engine, "connect")
    def set_search_path(dbapi_connection, connection_record):
        cursor = dbapi_connection.cursor()
        cursor.execute(f"SET search_path TO {POSTGRES_SCHEMA}, public")
        cursor.close()
elif is_mysql:
    # MariaDB/MySQL settings (legacy support)
    engine = create_engine(
        DATABASE_URL,
        poolclass=QueuePool,
        pool_size=10,
        max_overflow=20,
        pool_pre_ping=True,  # Verify connections before using
        pool_recycle=3600,   # Recycle connections after 1 hour
    )

    # Set charset for MySQL connections
    @event.listens_for(engine, "connect")
    def set_charset(dbapi_connection, connection_record):
        cursor = dbapi_connection.cursor()
        cursor.execute("SET NAMES utf8mb4")
        cursor.execute("SET CHARACTER SET utf8mb4")
        cursor.close()
else:
    # Other databases
    engine = create_engine(
        DATABASE_URL,
        poolclass=QueuePool,
        pool_size=10,
        max_overflow=20,
        pool_pre_ping=True,
    )

SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)

Base = declarative_base()


def get_db():
    """Dependency to get database session."""
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


def init_db():
    """Initialize database tables."""
    from . import models  # noqa
    Base.metadata.create_all(bind=engine)

    # Run migrations for new columns
    _run_migrations()


def _run_migrations():
    """Run any necessary migrations for new columns."""
    from sqlalchemy import text, inspect

    with engine.connect() as conn:
        inspector = inspect(engine)

        # Check and add access_token to fret_invoices
        fret_columns = [c['name'] for c in inspector.get_columns('fret_invoices')]
        if 'access_token' not in fret_columns:
            print("[MIGRATION] Adding access_token column to fret_invoices...")
            conn.execute(text("ALTER TABLE fret_invoices ADD COLUMN access_token VARCHAR(100)"))
            conn.commit()
            print("[MIGRATION] Done")

        # Check and add access_token to fddq_invoices
        fddq_columns = [c['name'] for c in inspector.get_columns('fddq_invoices')]
        if 'access_token' not in fddq_columns:
            print("[MIGRATION] Adding access_token column to fddq_invoices...")
            conn.execute(text("ALTER TABLE fddq_invoices ADD COLUMN access_token VARCHAR(100)"))
            conn.commit()
            print("[MIGRATION] Done")

        # Check and add declared_value_usd to shipments
        if 'shipments' in inspector.get_table_names():
            shipment_columns = [c['name'] for c in inspector.get_columns('shipments')]
            if 'declared_value_usd' not in shipment_columns:
                print("[MIGRATION] Adding declared_value_usd column to shipments...")
                conn.execute(text("ALTER TABLE shipments ADD COLUMN declared_value_usd DECIMAL(10, 2)"))
                conn.commit()
                print("[MIGRATION] Done")

        # Check and add shipper/consignee fields to tracked_shipments
        if 'tracked_shipments' in inspector.get_table_names():
            tracked_columns = [c['name'] for c in inspector.get_columns('tracked_shipments')]

            # Shipper fields
            if 'shipper_name' not in tracked_columns:
                print("[MIGRATION] Adding shipper_name column to tracked_shipments...")
                conn.execute(text("ALTER TABLE tracked_shipments ADD COLUMN shipper_name VARCHAR(200)"))
                conn.commit()
                print("[MIGRATION] Done")
            if 'shipper_address' not in tracked_columns:
                print("[MIGRATION] Adding shipper_address column to tracked_shipments...")
                conn.execute(text("ALTER TABLE tracked_shipments ADD COLUMN shipper_address TEXT"))
                conn.commit()
                print("[MIGRATION] Done")
            if 'shipper_city' not in tracked_columns:
                print("[MIGRATION] Adding shipper_city column to tracked_shipments...")
                conn.execute(text("ALTER TABLE tracked_shipments ADD COLUMN shipper_city VARCHAR(100)"))
                conn.commit()
                print("[MIGRATION] Done")
            if 'shipper_country' not in tracked_columns:
                print("[MIGRATION] Adding shipper_country column to tracked_shipments...")
                conn.execute(text("ALTER TABLE tracked_shipments ADD COLUMN shipper_country VARCHAR(100)"))
                conn.commit()
                print("[MIGRATION] Done")

            # Consignee fields
            if 'consignee_name' not in tracked_columns:
                print("[MIGRATION] Adding consignee_name column to tracked_shipments...")
                conn.execute(text("ALTER TABLE tracked_shipments ADD COLUMN consignee_name VARCHAR(200)"))
                conn.commit()
                print("[MIGRATION] Done")
            if 'consignee_address' not in tracked_columns:
                print("[MIGRATION] Adding consignee_address column to tracked_shipments...")
                conn.execute(text("ALTER TABLE tracked_shipments ADD COLUMN consignee_address TEXT"))
                conn.commit()
                print("[MIGRATION] Done")
            if 'consignee_city' not in tracked_columns:
                print("[MIGRATION] Adding consignee_city column to tracked_shipments...")
                conn.execute(text("ALTER TABLE tracked_shipments ADD COLUMN consignee_city VARCHAR(100)"))
                conn.commit()
                print("[MIGRATION] Done")
            if 'consignee_country' not in tracked_columns:
                print("[MIGRATION] Adding consignee_country column to tracked_shipments...")
                conn.execute(text("ALTER TABLE tracked_shipments ADD COLUMN consignee_country VARCHAR(100)"))
                conn.commit()
                print("[MIGRATION] Done")

        # Expand tracking_events columns to handle longer Ship24 status texts
        if 'tracking_events' in inspector.get_table_names():
            event_columns = {c['name']: c for c in inspector.get_columns('tracking_events')}

            # Convert status column to TEXT (unlimited length) - Ship24 can return very long status texts
            if 'status' in event_columns:
                status_col = event_columns['status']
                col_type = str(status_col.get('type', '')).upper()
                # Convert to TEXT if it's not already TEXT
                if 'TEXT' not in col_type:
                    print("[MIGRATION] Converting status column in tracking_events to TEXT...")
                    try:
                        if is_postgresql:
                            conn.execute(text("ALTER TABLE tracking_events ALTER COLUMN status TYPE TEXT"))
                        else:
                            conn.execute(text("ALTER TABLE tracking_events MODIFY COLUMN status TEXT"))
                        conn.commit()
                        print("[MIGRATION] Done")
                    except Exception as e:
                        print(f"[MIGRATION] Warning: Could not modify status column: {e}")

            # Check if status_code column needs to be expanded (from VARCHAR(20) to VARCHAR(100))
            if 'status_code' in event_columns:
                status_code_col = event_columns['status_code']
                col_type = str(status_code_col.get('type', '')).upper()
                # Check if it's a smaller varchar that needs expansion
                if 'VARCHAR' in col_type:
                    try:
                        col_length = getattr(status_code_col.get('type'), 'length', 0) or 0
                        if col_length < 100:
                            print("[MIGRATION] Expanding status_code column in tracking_events to VARCHAR(100)...")
                            if is_postgresql:
                                conn.execute(text("ALTER TABLE tracking_events ALTER COLUMN status_code TYPE VARCHAR(100)"))
                            else:
                                conn.execute(text("ALTER TABLE tracking_events MODIFY COLUMN status_code VARCHAR(100)"))
                            conn.commit()
                            print("[MIGRATION] Done")
                    except Exception as e:
                        print(f"[MIGRATION] Warning: Could not modify status_code column: {e}")
