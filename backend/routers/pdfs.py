"""API routes: pdfs."""
import os
import mimetypes
from pathlib import Path
from typing import Optional
from urllib.parse import quote

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import FileResponse
from sqlalchemy.orm import Session

from ..database import get_db
from ..models import (
    User,
    FretInvoice, FretDocument, FddqInvoice, FddqDocument
)
from ..auth import (
    is_multi_tenant_mode,
    get_current_user,
)

from ..common import (
    logger,
)

router = APIRouter()


# ============== PDF Download Endpoints ==============

def _pdf_path_looks_like_main_invoice(pdf_path: Optional[str], invoice_number: str) -> bool:
    """Heuristic: does the stored pdf_path actually point to the main invoice?

    A previous bug picked any PDF attachment (e.g. customs declaration) as the
    main invoice and cached its path. This catches those entries by filename so
    the endpoint can re-render the real invoice from Odoo's portal report.
    """
    if not pdf_path:
        return False
    name = Path(pdf_path).name.lower()
    inv_lower = invoice_number.lower()
    inv_normalized = inv_lower.replace('-', '').replace('_', '').replace(' ', '')
    if inv_lower in name:
        return True
    if inv_normalized in name.replace('-', '').replace('_', '').replace(' ', ''):
        return True
    from ..api_sync import _ATTACHMENT_FILENAME_HINTS
    if any(kw in name for kw in _ATTACHMENT_FILENAME_HINTS):
        return False
    return True


def _fetch_invoice_pdf_on_demand(inv, subfolder: str, request: Request, db: Session) -> Optional[Path]:
    """Recovery path: render the invoice PDF from Odoo and persist the path.

    Normal sync writes the proper PDF to disk via the portal report. This is
    only triggered by the view endpoint when the on-disk file is missing or
    the cached path is suspicious — e.g. the user deleted the file or the row
    predates the portal-render sync.
    """
    if not getattr(inv, 'odoo_id', None):
        return None

    odoo_url = None
    odoo_username = None
    odoo_password = None

    if is_multi_tenant_mode():
        owner = None
        if getattr(inv, 'user_id', None):
            owner = db.query(User).filter(User.id == inv.user_id).first()
        if not owner:
            owner = get_current_user(request)
        if owner and owner.odoo_password_encrypted:
            from ..crypto import decrypt_credential
            odoo_url = owner.odoo_url
            odoo_username = owner.odoo_username
            odoo_password = decrypt_credential(owner.odoo_password_encrypted)
    else:
        odoo_url = os.getenv("ODOO_URL")
        odoo_username = os.getenv("ODOO_USER")
        odoo_password = os.getenv("ODOO_PASSWORD")

    if not odoo_username or not odoo_password:
        return None

    try:
        from ..odoo_api_client import OdooAPIClient
        client = OdooAPIClient(url=odoo_url, username=odoo_username, password=odoo_password)
        client.authenticate()

        saved_path = client.render_portal_invoice_pdf(
            inv.odoo_id, inv.invoice_number, subfolder=subfolder
        )

        if not saved_path:
            # Last resort: try a strict attachment match (no "first PDF"
            # fallback — that's how we wrongly served declarations before).
            saved_path = client.download_invoice_pdf(
                inv.odoo_id, inv.invoice_number, subfolder=subfolder
            )

        if not saved_path:
            return None

        inv.pdf_path = saved_path
        db.commit()
        logger.info(f"[PDF] On-demand fetched {inv.invoice_number} -> {saved_path}")
        return Path(saved_path)
    except Exception as e:
        logger.warning(f"[PDF] On-demand fetch failed for {inv.invoice_number}: {e}")
        return None


def _serve_invoice_pdf(inv, subfolder: str, request: Request, db: Session) -> FileResponse:
    # Sync writes the proper Antelope invoice PDF to disk for each invoice via
    # the Odoo portal report. Serve straight from disk when we have it. Only
    # fall back to an on-demand render when the file is missing (e.g. user
    # deleted it, or the row predates the portal-render sync).
    if inv.pdf_path and _pdf_path_looks_like_main_invoice(inv.pdf_path, inv.invoice_number):
        cached = Path(inv.pdf_path)
        if cached.exists():
            return FileResponse(
                cached,
                media_type="application/pdf",
                headers={"Content-Disposition": f"inline; filename=\"{inv.invoice_number}.pdf\""}
            )

    fresh = _fetch_invoice_pdf_on_demand(inv, subfolder, request, db)
    if fresh and fresh.exists():
        return FileResponse(
            fresh,
            media_type="application/pdf",
            headers={"Content-Disposition": f"inline; filename=\"{inv.invoice_number}.pdf\""}
        )

    raise HTTPException(status_code=404, detail="PDF not found")


@router.get("/api/pdf/fret/{invoice_id}")
def download_fret_pdf(invoice_id: int, request: Request, db: Session = Depends(get_db)):
    """Download FRET invoice PDF."""
    inv = db.query(FretInvoice).filter(FretInvoice.id == invoice_id).first()
    if not inv:
        raise HTTPException(status_code=404, detail="PDF not found")
    return _serve_invoice_pdf(inv, "fret", request, db)


@router.get("/api/pdf/fddq/{invoice_id}")
def download_fddq_pdf(invoice_id: int, request: Request, db: Session = Depends(get_db)):
    """Download FDDQ invoice PDF."""
    inv = db.query(FddqInvoice).filter(FddqInvoice.id == invoice_id).first()
    if not inv:
        raise HTTPException(status_code=404, detail="PDF not found")
    return _serve_invoice_pdf(inv, "fddq", request, db)


@router.get("/api/pdf/document/{document_id}")
def download_document_pdf(document_id: int, db: Session = Depends(get_db)):
    """Download OB/IB document PDF."""
    doc = db.query(FretDocument).filter(FretDocument.id == document_id).first()

    if not doc or not doc.pdf_path:
        raise HTTPException(status_code=404, detail="Document not found")

    path = Path(doc.pdf_path)
    if not path.exists():
        raise HTTPException(status_code=404, detail="Document file not found")

    # Detect media type from file extension
    media_type, _ = mimetypes.guess_type(str(path))
    if not media_type:
        media_type = "application/octet-stream"

    # Properly encode filename for Content-Disposition header
    filename = doc.document_name or path.name
    encoded_filename = quote(filename)

    return FileResponse(
        path,
        media_type=media_type,
        headers={
            "Content-Disposition": f"inline; filename=\"{encoded_filename}\"; filename*=UTF-8''{encoded_filename}"
        }
    )


@router.get("/api/pdf/fddq-document/{document_id}")
def download_fddq_document_pdf(document_id: int, db: Session = Depends(get_db)):
    """Download FDDQ attached document (declaration or invoice PDF)."""
    try:
        doc = db.query(FddqDocument).filter(FddqDocument.id == document_id).first()

        if not doc:
            raise HTTPException(status_code=404, detail=f"Document with id {document_id} not found in database")

        if not doc.pdf_path:
            raise HTTPException(status_code=404, detail=f"Document {doc.document_name} has no pdf_path set (file not downloaded)")

        path = Path(doc.pdf_path)
        if not path.exists():
            raise HTTPException(status_code=404, detail=f"Document file not found at: {doc.pdf_path}")

        # Detect media type from file extension
        media_type, _ = mimetypes.guess_type(str(path))
        if not media_type:
            media_type = "application/octet-stream"

        # Properly encode filename for Content-Disposition header
        filename = doc.document_name or path.name
        # Use RFC 5987 encoding for non-ASCII characters
        encoded_filename = quote(filename)

        return FileResponse(
            path,
            media_type=media_type,
            headers={
                "Content-Disposition": f"inline; filename=\"{encoded_filename}\"; filename*=UTF-8''{encoded_filename}"
            }
        )
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error serving FDDQ document {document_id}: {e}")
        raise HTTPException(status_code=500, detail=f"Error serving document: {str(e)}")
