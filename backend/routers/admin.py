"""API routes: admin."""
import os
import re
import asyncio
import json
from pathlib import Path
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import StreamingResponse
from sqlalchemy.orm import Session
from sqlalchemy import or_, func, desc

from ..database import get_db
from ..models import (
    FretInvoice, FretDocument, AwbEntry,
    FddqInvoice, FddqDocument, InvoiceMatch, Shipment, ShipmentCost, ParsingError
)
from ..matcher import InvoiceMatcher
from ..pdf_parser import PdfParser

from ..common import (
    logger,
    determine_shipment_direction,
)

from .sync import create_shipments_from_data

router = APIRouter()


# ============== Debug Endpoint ==============

@router.get("/api/debug")
def debug_info(db: Session = Depends(get_db)):
    """Debug endpoint to check database state."""
    # Count records
    fret_count = db.query(FretInvoice).count()
    fret_with_pdf = db.query(FretInvoice).filter(FretInvoice.pdf_path.isnot(None)).count()

    doc_count = db.query(FretDocument).count()
    doc_with_pdf = db.query(FretDocument).filter(FretDocument.pdf_path.isnot(None)).count()
    doc_parsed = db.query(FretDocument).filter(FretDocument.parsed == True).count()

    awb_count = db.query(AwbEntry).count()

    fddq_count = db.query(FddqInvoice).count()
    fddq_with_pdf = db.query(FddqInvoice).filter(FddqInvoice.pdf_path.isnot(None)).count()
    fddq_with_awb = db.query(FddqInvoice).filter(FddqInvoice.awb_number.isnot(None)).count()

    match_count = db.query(InvoiceMatch).count()

    # Sample data
    sample_fddq = db.query(FddqInvoice).limit(5).all()
    sample_awb = db.query(AwbEntry).limit(5).all()

    # Check PDF storage
    pdf_path = Path(os.getenv("PDF_STORAGE_PATH", "./data/pdfs"))
    pdf_files = list(pdf_path.rglob("*.pdf")) if pdf_path.exists() else []

    return {
        "fret_invoices": {
            "total": fret_count,
            "with_pdf": fret_with_pdf
        },
        "fret_documents": {
            "total": doc_count,
            "with_pdf": doc_with_pdf,
            "parsed": doc_parsed
        },
        "awb_entries": {
            "total": awb_count,
            "sample": [
                {"awb": e.awb_number, "origin": e.origin, "dest": e.destination}
                for e in sample_awb
            ]
        },
        "fddq_invoices": {
            "total": fddq_count,
            "with_pdf": fddq_with_pdf,
            "with_awb": fddq_with_awb,
            "sample": [
                {"number": f.invoice_number, "awb": f.awb_number, "pdf": f.pdf_path}
                for f in sample_fddq
            ]
        },
        "matches": {
            "total": match_count
        },
        "pdf_storage": {
            "path": str(pdf_path),
            "exists": pdf_path.exists(),
            "file_count": len(pdf_files),
            "sample_files": [str(f.name) for f in pdf_files[:10]]
        }
    }


@router.get("/api/debug/parsing-errors")
def get_parsing_errors(
    document_type: Optional[str] = Query(None, description="Filter by document type (fddq, ob, antelope)"),
    resolved: Optional[bool] = Query(None, description="Filter by resolved status"),
    limit: int = Query(100, ge=1, le=500),
    offset: int = Query(0, ge=0),
    db: Session = Depends(get_db)
):
    """
    Get parsing errors for debugging and quality monitoring.

    Returns list of parsing errors with summary statistics.
    """
    query = db.query(ParsingError)

    if document_type:
        query = query.filter(ParsingError.document_type == document_type)
    if resolved is not None:
        query = query.filter(ParsingError.resolved == resolved)

    total = query.count()
    errors = query.order_by(desc(ParsingError.created_at)).offset(offset).limit(limit).all()

    # Summary by type
    summary = db.query(
        ParsingError.document_type,
        ParsingError.error_type,
        func.count(ParsingError.id).label("count")
    ).filter(
        ParsingError.resolved == False
    ).group_by(
        ParsingError.document_type,
        ParsingError.error_type
    ).all()

    return {
        "total": total,
        "unresolved_summary": [
            {"document_type": s[0], "error_type": s[1], "count": s[2]}
            for s in summary
        ],
        "errors": [
            {
                "id": e.id,
                "document_type": e.document_type,
                "document_name": e.document_name,
                "document_path": e.document_path,
                "error_type": e.error_type,
                "field_name": e.field_name,
                "error_message": e.error_message,
                "actual_value": e.actual_value,
                "expected_value": e.expected_value,
                "resolved": e.resolved,
                "created_at": e.created_at.isoformat() if e.created_at else None
            }
            for e in errors
        ]
    }


@router.post("/api/debug/parsing-errors/{error_id}/resolve")
def resolve_parsing_error(error_id: int, db: Session = Depends(get_db)):
    """Mark a parsing error as resolved."""
    error = db.query(ParsingError).filter(ParsingError.id == error_id).first()
    if not error:
        raise HTTPException(status_code=404, detail="Error not found")

    error.resolved = True
    db.commit()
    return {"success": True, "id": error_id}


@router.delete("/api/debug/parsing-errors")
def clear_resolved_errors(db: Session = Depends(get_db)):
    """Delete all resolved parsing errors."""
    deleted = db.query(ParsingError).filter(ParsingError.resolved == True).delete()
    db.commit()
    return {"deleted": deleted}


@router.get("/api/debug/fddq/{invoice_id}")
def debug_fddq_pdf(invoice_id: int, db: Session = Depends(get_db)):
    """Debug: View raw text extracted from a FDDQ PDF."""
    import pdfplumber

    fddq = db.query(FddqInvoice).filter(FddqInvoice.id == invoice_id).first()
    if not fddq:
        raise HTTPException(status_code=404, detail="FDDQ not found")

    if not fddq.pdf_path:
        return {"error": "No PDF path", "invoice": fddq.invoice_number}

    pdf_path = Path(fddq.pdf_path)
    if not pdf_path.exists():
        return {"error": "PDF file not found", "path": str(pdf_path)}

    try:
        with pdfplumber.open(pdf_path) as pdf:
            text = ""
            for i, page in enumerate(pdf.pages):
                page_text = page.extract_text() or ""
                text += f"\n=== PAGE {i+1} ===\n{page_text}"

        # Try to find AWB patterns
        awb_patterns = [
            (r"AWB[:\s]*(\d{10})", "AWB: followed by 10 digits"),
            (r"N°\s*AWB[:\s]*(\d{10})", "N° AWB: followed by 10 digits"),
            (r"LTA[:\s]*(\d{10})", "LTA: followed by 10 digits"),
            (r"Airwaybill[:\s]*(\d{10})", "Airwaybill: followed by 10 digits"),
            (r"\b(\d{10})\b", "Any 10-digit number"),
        ]

        found_patterns = []
        for pattern, desc in awb_patterns:
            matches = re.findall(pattern, text, re.IGNORECASE)
            if matches:
                found_patterns.append({"pattern": desc, "matches": matches})

        return {
            "invoice_number": fddq.invoice_number,
            "pdf_path": str(pdf_path),
            "raw_text": text,
            "text_length": len(text),
            "found_patterns": found_patterns
        }
    except Exception as e:
        return {"error": str(e), "path": str(pdf_path)}


@router.get("/api/debug/fret/{invoice_id}")
def debug_fret_pdf(invoice_id: int, db: Session = Depends(get_db)):
    """Debug: View raw text extracted from a FRET (Antelope) PDF and test parsing."""
    import pdfplumber

    fret = db.query(FretInvoice).filter(FretInvoice.id == invoice_id).first()
    if not fret:
        raise HTTPException(status_code=404, detail="FRET invoice not found")

    result = {
        "invoice_number": fret.invoice_number,
        "current_amount": float(fret.amount) if fret.amount else None,
        "pdf_path": fret.pdf_path,
        "exchange_rate": float(fret.exchange_rate) if fret.exchange_rate else None,
    }

    if not fret.pdf_path:
        result["error"] = "No PDF path set for this invoice"
        return result

    pdf_path = Path(fret.pdf_path)
    if not pdf_path.exists():
        result["error"] = f"PDF file not found at: {pdf_path}"
        return result

    try:
        with pdfplumber.open(pdf_path) as pdf:
            text = ""
            for i, page in enumerate(pdf.pages):
                page_text = page.extract_text() or ""
                text += f"\n=== PAGE {i+1} ===\n{page_text}"

        result["raw_text"] = text
        result["text_length"] = len(text)

        # Test the Antelope parser
        parsed = PdfParser.parse_antelope_invoice(str(pdf_path))
        result["parsed_data"] = {
            "total_eur": parsed.get("total_eur"),
            "exchange_rate": parsed.get("exchange_rate"),
            "sequence_number": parsed.get("sequence_number"),
            "shipment_count": parsed.get("shipment_count"),
            "payment_date": parsed.get("payment_date").isoformat() if parsed.get("payment_date") else None,
            "amount_due": parsed.get("amount_due"),
        }

        # Find Total patterns in text - using the STRICT pattern
        import re

        # Strict pattern: 1-3 digits, then optional groups of space+3digits, then comma/dot+2digits
        strict_amount_pattern = r"(\d{1,3}(?:[\s\xa0]\d{3})*[,\.]\d{2})"
        total_patterns = [
            (r"(?:^|\n)\s*Total\s+" + strict_amount_pattern + r"\s*€", "Standalone Total (strict)"),
            (r"[Tt]otal\s+" + strict_amount_pattern + r"\s*€", "Any Total with € (strict)"),
            (r"[Tt]otal\s+([\d\s,\.]+)\s*€", "Any Total with € (loose)"),  # For comparison
        ]
        found_totals = []
        for pattern, desc in total_patterns:
            matches = re.findall(pattern, text, re.MULTILINE)
            if matches:
                found_totals.append({"pattern": desc, "matches": matches})
        result["found_totals"] = found_totals

        # Show lines containing "Total" for manual inspection
        total_lines = [line.strip() for line in text.split('\n') if 'Total' in line or 'total' in line]
        result["lines_with_total"] = total_lines[:10]  # First 10

        return result
    except Exception as e:
        result["error"] = str(e)
        return result


@router.get("/api/debug/fret-list")
def debug_fret_list(limit: int = 10, db: Session = Depends(get_db)):
    """Debug: List FRET invoices with their PDF and amount status."""
    frets = db.query(FretInvoice).order_by(FretInvoice.invoice_date.desc()).limit(limit).all()

    result = []
    for fret in frets:
        result.append({
            "id": fret.id,
            "invoice_number": fret.invoice_number,
            "amount": float(fret.amount) if fret.amount else None,
            "pdf_path": fret.pdf_path,
            "has_pdf": bool(fret.pdf_path),
            "pdf_exists": Path(fret.pdf_path).exists() if fret.pdf_path else False,
        })

    return {
        "total_fret": db.query(FretInvoice).count(),
        "with_pdf_path": db.query(FretInvoice).filter(FretInvoice.pdf_path.isnot(None)).count(),
        "with_amount": db.query(FretInvoice).filter(FretInvoice.amount.isnot(None), FretInvoice.amount > 0).count(),
        "invoices": result
    }


@router.get("/api/debug/fddq-list")
def debug_fddq_list(limit: int = 20, db: Session = Depends(get_db)):
    """Debug: List FDDQ invoices with their documents status."""
    fddqs = db.query(FddqInvoice).order_by(FddqInvoice.invoice_date.desc()).limit(limit).all()

    result = []
    for fddq in fddqs:
        docs = db.query(FddqDocument).filter(FddqDocument.fddq_invoice_id == fddq.id).all()
        docs_info = [{
            "name": d.document_name,
            "type": d.document_type,
            "has_pdf": bool(d.pdf_path),
            "pdf_exists": Path(d.pdf_path).exists() if d.pdf_path else False
        } for d in docs]

        result.append({
            "id": fddq.id,
            "invoice_number": fddq.invoice_number,
            "odoo_id": fddq.odoo_id,
            "pdf_path": fddq.pdf_path,
            "has_pdf": bool(fddq.pdf_path),
            "pdf_exists": Path(fddq.pdf_path).exists() if fddq.pdf_path else False,
            "documents_count": len(docs),
            "documents": docs_info
        })

    total_docs = db.query(FddqDocument).count()
    docs_with_pdf = db.query(FddqDocument).filter(FddqDocument.pdf_path.isnot(None)).count()

    return {
        "total_fddq": db.query(FddqInvoice).count(),
        "with_pdf_path": db.query(FddqInvoice).filter(FddqInvoice.pdf_path.isnot(None)).count(),
        "total_fddq_documents": total_docs,
        "documents_with_pdf": docs_with_pdf,
        "invoices": result
    }


@router.post("/api/reparse")
def reparse_documents(db: Session = Depends(get_db)):
    """Force re-parse all documents and re-run matching."""
    # Reset parsed status
    db.query(FretDocument).update({FretDocument.parsed: False})
    db.query(AwbEntry).delete()
    db.query(InvoiceMatch).delete()
    db.commit()

    # Re-parse documents
    docs = db.query(FretDocument).filter(FretDocument.pdf_path.isnot(None)).all()
    matcher = InvoiceMatcher(db)

    parsed_count = 0
    awb_count = 0
    for doc in docs:
        try:
            count = matcher.parse_and_store_document(doc)
            awb_count += count
            parsed_count += 1
            print(f"Parsed {doc.document_name}: {count} AWBs")
        except Exception as e:
            print(f"Error parsing {doc.document_name}: {e}")

    # Re-parse FDDQ for AWB
    fddqs = db.query(FddqInvoice).filter(FddqInvoice.pdf_path.isnot(None)).all()
    fddq_awb_count = 0
    for fddq in fddqs:
        try:
            if matcher.update_fddq_awb(fddq):
                fddq_awb_count += 1
                print(f"FDDQ {fddq.invoice_number}: AWB {fddq.awb_number}")
        except Exception as e:
            print(f"Error parsing FDDQ {fddq.invoice_number}: {e}")

    # Run matching
    match_stats = matcher.run_matching()

    return {
        "documents_parsed": parsed_count,
        "awb_extracted": awb_count,
        "fddq_with_awb": fddq_awb_count,
        "matching": match_stats
    }


@router.post("/api/reparse-ob-addresses")
def reparse_ob_addresses(db: Session = Depends(get_db)):
    """
    Re-parse OB/IB documents to extract SHPR/CNEE addresses with improved parser.
    Updates existing AwbEntry and Shipment records without deleting data.
    """
    import time
    start_time = time.time()

    # Get all OB/IB documents with PDFs
    docs = db.query(FretDocument).filter(
        FretDocument.pdf_path.isnot(None),
        FretDocument.document_type.in_(['OB', 'IB'])
    ).all()

    if not docs:
        return {"total_documents": 0, "message": "No OB/IB documents found"}

    logger.info(f"[REPARSE] Starting OB/IB address re-parse for {len(docs)} documents")

    updated_awb = 0
    updated_shipments = 0
    errors = []

    for doc in docs:
        try:
            # Parse the document
            parsed = PdfParser.parse_ob_ib(doc.pdf_path)

            for awb_entry in parsed.get("awb_entries", []):
                awb_number = awb_entry.get("awb_number")
                if not awb_number:
                    continue

                # Update AwbEntry
                existing_awb = db.query(AwbEntry).filter(
                    AwbEntry.awb_number == awb_number,
                    AwbEntry.fret_document_id == doc.id
                ).first()

                if existing_awb:
                    # Update address fields
                    if awb_entry.get("shipper_name"):
                        existing_awb.shipper_name = awb_entry["shipper_name"]
                    if awb_entry.get("shipper_address"):
                        existing_awb.shipper_address = awb_entry["shipper_address"]
                    if awb_entry.get("consignee_name"):
                        existing_awb.consignee_name = awb_entry["consignee_name"]
                    if awb_entry.get("consignee_address"):
                        existing_awb.consignee_address = awb_entry["consignee_address"]
                    updated_awb += 1

                # Update Shipment
                shipment = db.query(Shipment).filter(
                    Shipment.awb_number == awb_number
                ).first()

                if shipment:
                    if awb_entry.get("shipper_name"):
                        shipment.shipper_name = awb_entry["shipper_name"]
                    if awb_entry.get("shipper_address"):
                        shipment.shipper_address = awb_entry["shipper_address"]
                    if awb_entry.get("consignee_name"):
                        shipment.consignee_name = awb_entry["consignee_name"]
                    if awb_entry.get("consignee_address"):
                        shipment.consignee_address = awb_entry["consignee_address"]

                    # Recalculate direction with updated address info
                    shipment.direction = determine_shipment_direction(
                        shipment.origin, shipment.destination,
                        shipment.shipper_name, shipment.shipper_address,
                        shipment.consignee_name, shipment.consignee_address
                    )

                    updated_shipments += 1

            db.commit()
            logger.debug(f"[REPARSE] Parsed {doc.document_name}")

        except Exception as e:
            logger.error(f"[REPARSE] Error parsing {doc.document_name}: {e}")
            errors.append({"document": doc.document_name, "error": str(e)})

    elapsed = time.time() - start_time
    logger.info(f"[REPARSE] OB/IB address re-parse complete: {updated_awb} AWB, {updated_shipments} shipments in {elapsed:.2f}s")

    return {
        "total_documents": len(docs),
        "updated_awb_entries": updated_awb,
        "updated_shipments": updated_shipments,
        "errors": errors,
        "elapsed_seconds": round(elapsed, 2),
        "message": f"Re-parsed {len(docs)} documents, updated {updated_awb} AWB entries and {updated_shipments} shipments"
    }


@router.post("/api/reparse-fddq-amounts")
def reparse_fddq_amounts(db: Session = Depends(get_db)):
    """
    Force re-parse ALL FDDQ invoice amounts from PDFs using parallel processing.
    Uses all available CPU cores for maximum speed.
    """
    import time
    from ..parallel_parser import parse_fddq_batch, CPU_COUNT

    start_time = time.time()
    logger.info(f"Starting parallel FDDQ amount re-parse with {CPU_COUNT} workers")

    # Get all FDDQ with PDFs
    fddqs = db.query(FddqInvoice).filter(FddqInvoice.pdf_path.isnot(None)).all()
    if not fddqs:
        return {"total_fddq": 0, "amounts_updated": 0, "errors": [], "message": "No FDDQ invoices with PDFs found"}

    # Create mapping of path -> fddq for quick lookup
    path_to_fddq = {fddq.pdf_path: fddq for fddq in fddqs}
    pdf_paths = list(path_to_fddq.keys())

    # Parse all PDFs in parallel
    parse_results = parse_fddq_batch(pdf_paths)

    # Update database with results
    updated_count = 0
    errors = []

    for path, result in parse_results.items():
        fddq = path_to_fddq.get(path)
        if not fddq:
            continue

        if result["error"]:
            errors.append(f"{fddq.invoice_number}: {result['error']}")
            continue

        data = result["data"]
        if not data:
            continue

        old_amount = float(fddq.amount) if fddq.amount else None

        # Update fields from parsed data
        if data.get("awb_number"):
            fddq.awb_number = data["awb_number"]
        if data.get("ddq_reference"):
            fddq.ddq_reference = data["ddq_reference"]
        if data.get("customs_value"):
            fddq.customs_value = data["customs_value"]
        if data.get("shipper_name"):
            fddq.shipper_name = data["shipper_name"]
        if data.get("shipper_address"):
            fddq.shipper_address = data["shipper_address"]
        if data.get("consignee_name"):
            fddq.consignee_name = data["consignee_name"]
        if data.get("consignee_address"):
            fddq.consignee_address = data["consignee_address"]
        # Accept 0.00 as valid amount (non-taxable items)
        if data.get("total_amount") is not None:
            fddq.amount = data["total_amount"]

        new_amount = float(fddq.amount) if fddq.amount else None
        if old_amount != new_amount:
            updated_count += 1
            logger.info(f"FDDQ {fddq.invoice_number}: {old_amount} -> {new_amount}")

    # Commit all changes at once
    db.commit()

    elapsed = time.time() - start_time
    logger.info(f"FDDQ re-parse complete: {updated_count} amounts updated in {elapsed:.2f}s")

    return {
        "total_fddq": len(fddqs),
        "amounts_updated": updated_count,
        "errors": errors,
        "elapsed_seconds": round(elapsed, 2),
        "workers_used": CPU_COUNT,
        "message": f"Re-parsed {len(fddqs)} FDDQ invoices in {elapsed:.1f}s, updated {updated_count} amounts"
    }


@router.post("/api/reparse-fret-amounts")
def reparse_fret_amounts(db: Session = Depends(get_db)):
    """
    Force re-parse ALL FRET invoice amounts from PDFs (Antelope invoices) using parallel processing.
    Uses all available CPU cores for maximum speed.
    """
    import time
    from ..parallel_parser import parse_antelope_batch, CPU_COUNT

    start_time = time.time()
    logger.info(f"Starting parallel FRET amount re-parse with {CPU_COUNT} workers")

    # Get diagnostic counts
    total_fret_count = db.query(FretInvoice).count()
    fret_with_pdf_count = db.query(FretInvoice).filter(FretInvoice.pdf_path.isnot(None)).count()
    fret_with_empty_pdf = db.query(FretInvoice).filter(FretInvoice.pdf_path == "").count()

    # Get all FRET invoices with PDFs
    frets = db.query(FretInvoice).filter(
        FretInvoice.pdf_path.isnot(None),
        FretInvoice.pdf_path != ""
    ).all()

    if not frets:
        return {
            "total_fret_in_db": total_fret_count,
            "fret_with_pdf_path": fret_with_pdf_count,
            "fret_with_empty_pdf": fret_with_empty_pdf,
            "amounts_updated": 0,
            "errors": [],
            "message": "No FRET invoices with PDF paths found"
        }

    # Check which files actually exist
    existing_files = []
    missing_files = []
    path_to_fret = {}

    for fret in frets:
        if os.path.exists(fret.pdf_path):
            existing_files.append(fret.pdf_path)
            path_to_fret[fret.pdf_path] = fret
        else:
            missing_files.append({
                "invoice": fret.invoice_number,
                "path": fret.pdf_path
            })

    if not existing_files:
        return {
            "total_fret_in_db": total_fret_count,
            "fret_with_pdf_path": len(frets),
            "files_exist": 0,
            "files_missing": len(missing_files),
            "missing_files_sample": missing_files[:5],  # Show first 5
            "amounts_updated": 0,
            "errors": [],
            "message": "No PDF files found on disk"
        }

    # Parse all existing PDFs in parallel
    parse_results = parse_antelope_batch(existing_files)

    # Update database with results
    updated_count = 0
    errors = []
    no_amount_found = []
    parsed_amounts = []

    for path, result in parse_results.items():
        fret = path_to_fret.get(path)
        if not fret:
            continue

        if result["error"]:
            errors.append(f"{fret.invoice_number}: {result['error']}")
            continue

        data = result["data"]
        if not data:
            errors.append(f"{fret.invoice_number}: No data returned from parser")
            continue

        old_amount = float(fret.amount) if fret.amount else None

        # Track what was parsed
        if data.get("total_eur"):
            parsed_amounts.append({
                "invoice": fret.invoice_number,
                "old": old_amount,
                "new": data["total_eur"]
            })
            fret.amount = data["total_eur"]
        else:
            no_amount_found.append(fret.invoice_number)

        if data.get("exchange_rate"):
            fret.exchange_rate = data["exchange_rate"]
        if data.get("shipment_count"):
            fret.shipment_count = data["shipment_count"]
        if data.get("total_weight_kg"):
            fret.total_weight_kg = data["total_weight_kg"]
        if data.get("sequence_number"):
            fret.sequence_number = data["sequence_number"]

        new_amount = float(fret.amount) if fret.amount else None
        if old_amount != new_amount:
            updated_count += 1
            logger.info(f"FRET {fret.invoice_number}: {old_amount} -> {new_amount}")

    # Commit FRET updates
    db.commit()

    # Also update ShipmentCost records that reference these FRET invoices
    # This fixes the EUR amounts when exchange_rate was corrected
    shipment_costs_updated = 0
    for path, result in parse_results.items():
        fret = path_to_fret.get(path)
        if not fret or not result.get("data"):
            continue

        data = result["data"]
        new_rate = data.get("exchange_rate")
        if not new_rate:
            continue

        # Find ShipmentCosts linked to this FRET invoice by invoice_number
        costs = db.query(ShipmentCost).filter(
            ShipmentCost.cost_type == "fret",
            ShipmentCost.invoice_number == fret.invoice_number
        ).all()

        for cost in costs:
            # cost.amount contains USD, we need to recalculate amount_eur with new rate
            if cost.exchange_rate != new_rate and cost.amount:
                old_eur = cost.amount_eur
                cost.exchange_rate = new_rate
                cost.amount_eur = round(float(cost.amount) * new_rate, 2)
                shipment_costs_updated += 1
                logger.info(f"ShipmentCost {cost.id}: rate {cost.exchange_rate}, EUR {old_eur} -> {cost.amount_eur}")

    db.commit()

    elapsed = time.time() - start_time
    logger.info(f"FRET re-parse complete: {updated_count} amounts updated, {shipment_costs_updated} shipment costs recalculated in {elapsed:.2f}s")

    return {
        "total_fret_in_db": total_fret_count,
        "fret_with_pdf_path": len(frets),
        "files_exist": len(existing_files),
        "files_missing": len(missing_files),
        "missing_files_sample": missing_files[:3] if missing_files else [],
        "parsed_successfully": len(parsed_amounts),
        "no_amount_found": len(no_amount_found),
        "no_amount_invoices": no_amount_found[:5] if no_amount_found else [],
        "amounts_updated": updated_count,
        "shipment_costs_updated": shipment_costs_updated,
        "parsed_amounts_sample": parsed_amounts[:5] if parsed_amounts else [],
        "errors": errors[:10],  # Limit errors shown
        "total_errors": len(errors),
        "elapsed_seconds": round(elapsed, 2),
        "workers_used": CPU_COUNT,
        "message": f"Re-parsed {len(existing_files)} FRET PDFs in {elapsed:.1f}s, updated {updated_count} amounts, {shipment_costs_updated} shipment costs"
    }


@router.get("/api/reparse-stream/{parse_type}")
async def reparse_stream(parse_type: str, db: Session = Depends(get_db)):
    """
    Stream reparse progress via SSE.
    parse_type can be: 'fddq', 'fret', 'all'
    """
    import time
    import queue
    import threading
    from ..parallel_parser import parse_fddq_batch, parse_antelope_batch, CPU_COUNT

    progress_queue = queue.Queue()

    def progress_callback(completed, total, current_file):
        progress_queue.put({
            "completed": completed,
            "total": total,
            "percent": round((completed / total) * 100, 1) if total > 0 else 0,
            "current_file": os.path.basename(current_file) if current_file else None
        })

    def run_reparse():
        """Run reparse in a thread."""
        start_time = time.time()
        results = {"fddq": None, "fret": None, "errors": []}

        try:
            if parse_type in ('fddq', 'all'):
                progress_queue.put({"phase": "fddq", "message": "Parsing FDDQ invoices..."})
                fddqs = db.query(FddqInvoice).filter(FddqInvoice.pdf_path.isnot(None)).all()
                path_to_fddq = {fddq.pdf_path: fddq for fddq in fddqs}
                pdf_paths = list(path_to_fddq.keys())

                if pdf_paths:
                    parse_results = parse_fddq_batch(pdf_paths, progress_callback=progress_callback)

                    updated = 0
                    for path, result in parse_results.items():
                        fddq = path_to_fddq.get(path)
                        if not fddq or result["error"]:
                            if result["error"]:
                                results["errors"].append(f"FDDQ {fddq.invoice_number if fddq else path}: {result['error']}")
                            continue

                        data = result["data"]
                        if data:
                            old_amount = float(fddq.amount) if fddq.amount else None
                            if data.get("awb_number"):
                                fddq.awb_number = data["awb_number"]
                            if data.get("ddq_reference"):
                                fddq.ddq_reference = data["ddq_reference"]
                            if data.get("total_amount") is not None:
                                fddq.amount = data["total_amount"]
                            if old_amount != (float(fddq.amount) if fddq.amount else None):
                                updated += 1

                    db.commit()
                    results["fddq"] = {"total": len(fddqs), "updated": updated}

            if parse_type in ('fret', 'all'):
                progress_queue.put({"phase": "fret", "message": "Parsing FRET invoices..."})
                frets = db.query(FretInvoice).filter(FretInvoice.pdf_path.isnot(None)).all()
                path_to_fret = {fret.pdf_path: fret for fret in frets}
                pdf_paths = list(path_to_fret.keys())

                if pdf_paths:
                    parse_results = parse_antelope_batch(pdf_paths, progress_callback=progress_callback)

                    updated = 0
                    for path, result in parse_results.items():
                        fret = path_to_fret.get(path)
                        if not fret or result["error"]:
                            if result["error"]:
                                results["errors"].append(f"FRET {fret.invoice_number if fret else path}: {result['error']}")
                            continue

                        data = result["data"]
                        if data:
                            old_amount = float(fret.amount) if fret.amount else None
                            if data.get("total_eur") is not None:
                                fret.amount = data["total_eur"]
                            if data.get("exchange_rate"):
                                fret.exchange_rate = data["exchange_rate"]
                            if data.get("sequence_number"):
                                fret.sequence_number = data["sequence_number"]
                            if old_amount != (float(fret.amount) if fret.amount else None):
                                updated += 1

                    db.commit()

                    # Update ShipmentCost records with new exchange rates
                    progress_queue.put({"phase": "fret", "message": "Updating shipment costs..."})
                    shipment_costs_updated = 0
                    for path, result in parse_results.items():
                        fret = path_to_fret.get(path)
                        if not fret or result.get("error"):
                            continue

                        data = result.get("data", {})
                        new_rate = data.get("exchange_rate")
                        if not new_rate:
                            continue

                        # Find ShipmentCost records for this FRET invoice
                        costs = db.query(ShipmentCost).filter(
                            ShipmentCost.cost_type == "fret",
                            ShipmentCost.invoice_number == fret.invoice_number
                        ).all()

                        for cost in costs:
                            # Recalculate amount_eur with new rate if it changed
                            if cost.exchange_rate != new_rate and cost.amount:
                                cost.exchange_rate = new_rate
                                cost.amount_eur = round(float(cost.amount) * new_rate, 2)
                                shipment_costs_updated += 1

                    db.commit()
                    results["fret"] = {"total": len(frets), "updated": updated, "shipment_costs_updated": shipment_costs_updated}

            elapsed = time.time() - start_time
            progress_queue.put({
                "phase": "completed",
                "results": results,
                "elapsed_seconds": round(elapsed, 2),
                "workers_used": CPU_COUNT
            })

        except Exception as e:
            logger.error(f"Reparse error: {e}")
            progress_queue.put({"phase": "error", "error": str(e)})

        finally:
            progress_queue.put(None)  # Signal end

    # Start reparse in thread
    thread = threading.Thread(target=run_reparse)
    thread.start()

    async def generate():
        while True:
            try:
                item = progress_queue.get(timeout=30)
                if item is None:
                    break
                yield f"data: {json.dumps(item)}\n\n"
            except queue.Empty:
                yield f"data: {json.dumps({'heartbeat': True})}\n\n"
            await asyncio.sleep(0.1)

    return StreamingResponse(
        generate(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no"
        }
    )


@router.post("/api/fix-amounts")
def fix_invoice_amounts(db: Session = Depends(get_db)):
    """
    Fix FDDQ invoices with invalid amounts (e.g., AWB number as amount).
    Also re-create shipment costs with correct amounts.
    """
    from ..matcher import InvoiceMatcher
    matcher = InvoiceMatcher(db)

    fixed_fddq = 0
    fixed_shipments = 0

    # Fix FDDQ invoices with invalid amounts (> 10000€ likely means AWB was parsed as amount)
    fddqs = db.query(FddqInvoice).filter(
        or_(
            FddqInvoice.amount > 10000,
            FddqInvoice.amount.is_(None)
        )
    ).all()

    for fddq in fddqs:
        old_amount = fddq.amount
        if fddq.pdf_path:
            matcher.update_fddq_awb(fddq)
            if fddq.amount != old_amount and fddq.amount and fddq.amount < 10000:
                fixed_fddq += 1
                print(f"Fixed FDDQ {fddq.invoice_number}: {old_amount} -> {fddq.amount}")

    # Re-create shipment costs
    # First delete existing ShipmentCost and Shipment records
    db.query(ShipmentCost).delete()
    db.query(Shipment).delete()
    db.commit()

    # Re-create shipments from data
    import asyncio
    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    try:
        fixed_shipments = loop.run_until_complete(create_shipments_from_data(db))
    finally:
        loop.close()

    return {
        "fddq_fixed": fixed_fddq,
        "shipments_recreated": fixed_shipments,
        "message": f"Fixed {fixed_fddq} FDDQ invoices and recreated {fixed_shipments} shipments"
    }
