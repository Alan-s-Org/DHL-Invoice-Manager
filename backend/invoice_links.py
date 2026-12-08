"""FRET <-> DDQ links, read from the invoices themselves.

A FRET invoice lists the AWB of every shipment it bills (AwbEntry rows of its
OB documents) and a DDQ invoice carries the AWB of the shipment it taxes. Two
invoices that share an AWB belong to the same envoi, whether or not the parcel
was ever tracked. The links are the union of that join and the InvoiceMatch
rows written by the matcher, so a match shows up even before matching runs.
"""
from collections import defaultdict

from sqlalchemy.orm import Session

from .models import AwbEntry, FddqInvoice, FretDocument, FretInvoice, InvoiceMatch


def _awb(value):
    return "".join(str(value).split()) if value else None


def invoice_links(db: Session):
    """Return ({fret_id: [ddq summary]}, {ddq_id: [fret summary]}).

    Queries go through the tenant filter, so only the current user's
    invoices are linked.
    """
    pairs = {}  # (fret_id, ddq_id) -> awb

    fret_awbs = defaultdict(set)
    rows = (
        db.query(FretDocument.fret_invoice_id, AwbEntry.awb_number)
        .join(AwbEntry, AwbEntry.fret_document_id == FretDocument.id)
        .all()
    )
    for fret_id, awb in rows:
        awb = _awb(awb)
        if fret_id and awb:
            fret_awbs[awb].add(fret_id)

    ddqs = {
        d.id: d
        for d in db.query(FddqInvoice).all()
    }
    for d in ddqs.values():
        awb = _awb(d.awb_number)
        for fret_id in fret_awbs.get(awb, ()):
            pairs[(fret_id, d.id)] = awb

    for m in db.query(InvoiceMatch).all():
        pairs.setdefault((m.fret_invoice_id, m.fddq_invoice_id), _awb(m.awb_number))

    fret_ids = {f for f, _ in pairs}
    frets = {
        f.id: f
        for f in db.query(FretInvoice).filter(FretInvoice.id.in_(fret_ids)).all()
    } if fret_ids else {}

    by_fret, by_ddq = defaultdict(list), defaultdict(list)
    for (fret_id, ddq_id), awb in sorted(pairs.items()):
        fret, ddq = frets.get(fret_id), ddqs.get(ddq_id)
        if not fret or not ddq:
            continue  # the other side belongs to someone else or is gone
        by_fret[fret_id].append({
            "id": ddq.id,
            "invoice_number": ddq.invoice_number,
            "awb_number": awb,
            "amount": float(ddq.amount or 0),
            "status": ddq.status or "unpaid",
            "invoice_date": ddq.invoice_date.isoformat() if ddq.invoice_date else None,
            "due_date": ddq.due_date.isoformat() if ddq.due_date else None,
            "payment_link": ddq.payment_link,
        })
        by_ddq[ddq_id].append({
            "id": fret.id,
            "invoice_number": fret.invoice_number,
            "awb_number": awb,
            "amount": float(fret.amount or 0),
            "status": fret.status or "unpaid",
            "invoice_date": fret.invoice_date.isoformat() if fret.invoice_date else None,
            "due_date": fret.due_date.isoformat() if fret.due_date else None,
            "is_credit_note": bool(fret.is_credit_note),
        })
    return by_fret, by_ddq
