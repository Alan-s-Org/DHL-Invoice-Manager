"""Shared test setup: a throwaway SQLite database, multi-tenant mode.

Set before any backend module is imported, since the engine is created
at import time.
"""
import os
import tempfile

_tmp = tempfile.mkdtemp()
os.environ["DATABASE_URL"] = f"sqlite:///{_tmp}/test.db"
os.environ["PDF_STORAGE_PATH"] = f"{_tmp}/pdfs"
os.environ["APP_PASSWORD"] = ""  # multi-tenant mode
