"""Database configuration and session management."""
import os
from pathlib import Path
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker, declarative_base
from dotenv import load_dotenv

load_dotenv()

DATABASE_URL = os.getenv("DATABASE_URL", "sqlite:///./data/invoices.db")

# Ensure data directory exists for SQLite
if DATABASE_URL.startswith("sqlite:///"):
    db_path = DATABASE_URL.replace("sqlite:///", "")
    # Handle absolute paths (sqlite:////app/data/...)
    if db_path.startswith("/"):
        db_dir = Path(db_path).parent
    else:
        db_dir = Path(db_path).parent
    db_dir.mkdir(parents=True, exist_ok=True)

# Also ensure PDF storage directory exists
pdf_storage = Path(os.getenv("PDF_STORAGE_PATH", "./data/pdfs"))
pdf_storage.mkdir(parents=True, exist_ok=True)

# Create engine with SQLite-specific settings
engine = create_engine(
    DATABASE_URL,
    connect_args={"check_same_thread": False}  # Needed for SQLite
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
