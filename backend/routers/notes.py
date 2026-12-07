"""API routes: notes."""

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from ..database import get_db
from ..models import (
    FretInvoice, FddqInvoice, InvoiceNote
)
from pydantic import BaseModel


router = APIRouter()


# ============== Notes Endpoints ==============

class NoteCreate(BaseModel):
    content: str


class NoteUpdate(BaseModel):
    content: str


@router.get("/api/notes/{invoice_type}/{invoice_id}")
def get_invoice_notes(
    invoice_type: str,
    invoice_id: int,
    db: Session = Depends(get_db)
):
    """Get all notes for an invoice."""
    if invoice_type not in ("fret", "fddq"):
        raise HTTPException(status_code=400, detail="Invalid invoice type")

    notes = db.query(InvoiceNote).filter(
        InvoiceNote.invoice_type == invoice_type,
        InvoiceNote.invoice_id == invoice_id
    ).order_by(InvoiceNote.created_at.desc()).all()

    return {
        "notes": [
            {
                "id": note.id,
                "content": note.content,
                "created_at": note.created_at.isoformat() if note.created_at else None,
                "updated_at": note.updated_at.isoformat() if note.updated_at else None
            }
            for note in notes
        ]
    }


@router.post("/api/notes/{invoice_type}/{invoice_id}")
def create_invoice_note(
    invoice_type: str,
    invoice_id: int,
    note_data: NoteCreate,
    db: Session = Depends(get_db)
):
    """Create a new note for an invoice."""
    if invoice_type not in ("fret", "fddq"):
        raise HTTPException(status_code=400, detail="Invalid invoice type")

    # Validate invoice exists
    if invoice_type == "fret":
        invoice = db.query(FretInvoice).filter(FretInvoice.id == invoice_id).first()
    else:
        invoice = db.query(FddqInvoice).filter(FddqInvoice.id == invoice_id).first()

    if not invoice:
        raise HTTPException(status_code=404, detail="Invoice not found")

    note = InvoiceNote(
        invoice_type=invoice_type,
        invoice_id=invoice_id,
        content=note_data.content
    )
    db.add(note)
    db.commit()
    db.refresh(note)

    return {
        "id": note.id,
        "content": note.content,
        "created_at": note.created_at.isoformat() if note.created_at else None
    }


@router.put("/api/notes/{note_id}")
def update_invoice_note(
    note_id: int,
    note_data: NoteUpdate,
    db: Session = Depends(get_db)
):
    """Update an existing note."""
    note = db.query(InvoiceNote).filter(InvoiceNote.id == note_id).first()

    if not note:
        raise HTTPException(status_code=404, detail="Note not found")

    note.content = note_data.content
    db.commit()
    db.refresh(note)

    return {
        "id": note.id,
        "content": note.content,
        "created_at": note.created_at.isoformat() if note.created_at else None,
        "updated_at": note.updated_at.isoformat() if note.updated_at else None
    }


@router.delete("/api/notes/{note_id}")
def delete_invoice_note(note_id: int, db: Session = Depends(get_db)):
    """Delete a note."""
    note = db.query(InvoiceNote).filter(InvoiceNote.id == note_id).first()

    if not note:
        raise HTTPException(status_code=404, detail="Note not found")

    db.delete(note)
    db.commit()

    return {"status": "deleted", "id": note_id}
