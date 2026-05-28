"""
API-based sync module using Odoo XML-RPC API.
"""
import asyncio
import logging
import os
import re
import time
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Dict, Any, Optional, List

from sqlalchemy import or_

from .odoo_api_client import AsyncOdooAPIClient
from .sync_manager import sync_manager

logger = logging.getLogger("api-sync")


_ATTACHMENT_FILENAME_HINTS = ("declaration", "bordereau", "ddq", "awb", "_ob", "_ib")

# How far back the incremental sync re-scans, relative to the newest invoice
# date already in our DB. A 1-day buffer misses invoices that are *created*
# in Odoo after newer-dated ones (e.g. credit notes dated today push the
# watermark forward, then a backdated DHL invoice posted later falls behind
# it and is never fetched). Re-scanning a wide window is cheap because
# already-synced invoices are skipped, and it also refreshes their payment
# status. Override with SYNC_LOOKBACK_DAYS if needed.
SYNC_LOOKBACK_DAYS = int(os.getenv("SYNC_LOOKBACK_DAYS", "90"))


_AWB_10_DIGITS = re.compile(r'(?<!\d)(\d{10})(?!\d)')


def _extract_awb_from_document_names(doc_names: List[str]) -> Optional[str]:
    """Pull the 10-digit AWB out of FDDQ attachment filenames.

    Antelope's rendered invoice lays AWB out in a column (header row + value
    row) that the text-based AWB regex can't follow, but the attachments are
    named like ``1722971445_AWB.pdf`` / ``1722971445_invoices.pdf`` — the AWB
    is right there in the filename. Prefer the AWB document, then any name with
    a standalone 10-digit number.
    """
    awb_docs = [n for n in doc_names if n and 'awb' in n.lower()]
    ordered = awb_docs + [n for n in doc_names if n and n not in awb_docs]
    for name in ordered:
        m = _AWB_10_DIGITS.search(name)
        if m:
            return m.group(1)
    return None


def _needs_main_invoice_pdf(pdf_path: Optional[str], invoice_number: str) -> bool:
    """True when we should (re-)render the main invoice PDF for this row.

    Triggers when pdf_path is unset, the file was deleted from disk, or the
    cached filename looks like a supplementary attachment (customs declaration,
    AWB, OB/IB) — a residue of earlier matchers that wrote the wrong content
    under the main-invoice slot.
    """
    if not pdf_path:
        return True
    p = Path(pdf_path)
    if not p.exists():
        return True
    name = p.name.lower()
    inv_lower = invoice_number.lower()
    if inv_lower in name:
        return False
    inv_norm = inv_lower.replace('-', '').replace('_', '').replace(' ', '')
    if inv_norm in name.replace('-', '').replace('_', '').replace(' ', ''):
        return False
    return any(kw in name for kw in _ATTACHMENT_FILENAME_HINTS)


async def api_sync_invoices(
    db,
    username: str,
    password: str,
    user_id: int = None,
    since_date: date = None,
    progress_callback=None,
    odoo_url: str = None,
    odoo_db: str = None
) -> Dict[str, Any]:
    """
    Sync invoices using Odoo API (much faster than scraping).

    Args:
        db: Database session
        username: Odoo username
        password: Odoo password
        user_id: User ID for multi-tenant mode
        since_date: Only sync invoices after this date (incremental)
        progress_callback: Optional async callback for progress updates
        odoo_url: Odoo server URL (for multi-tenant mode)
        odoo_db: Odoo database name (for multi-tenant mode)

    Returns:
        Sync statistics
    """
    from .models import FretInvoice, FddqInvoice, FddqDocument, FretDocument, PaymentProof
    from .pdf_parser import PdfParser
    from .parallel_parser import parse_fddq_batch

    stats = {
        "fret_new": 0,
        "fret_updated": 0,
        "fret_skipped": 0,
        "fddq_new": 0,
        "fddq_updated": 0,
        "fddq_skipped": 0,
        "pdfs_downloaded": 0,
        "errors": [],
        "duration_seconds": 0,
    }

    start_time = time.time()

    phase = "connecting"
    fret_total = 0
    fddq_total = 0
    fret_processed = 0
    fddq_processed = 0

    async def notify(message: str, percent: int = 0):
        if progress_callback:
            await progress_callback(message, percent, stats, {
                "phase": phase,
                "fret_total": fret_total,
                "fret_processed": fret_processed,
                "fddq_total": fddq_total,
                "fddq_processed": fddq_processed,
            })

    try:
        await notify("Connexion à l'API Odoo...", 5)

        async with AsyncOdooAPIClient(
            url=odoo_url,
            db=odoo_db,
            username=username,
            password=password
        ) as client:
            # Determine incremental dates SEPARATELY for FRET and FDDQ
            fret_since_date = since_date
            fddq_since_date = since_date

            if since_date is None:
                # Get the most recent FRET invoice date
                latest_fret = db.query(FretInvoice.invoice_date).filter(
                    FretInvoice.user_id == user_id if user_id else True
                ).order_by(FretInvoice.invoice_date.desc()).first()

                # Get the most recent FDDQ invoice date
                latest_fddq = db.query(FddqInvoice.invoice_date).filter(
                    FddqInvoice.user_id == user_id if user_id else True
                ).order_by(FddqInvoice.invoice_date.desc()).first()

                # Use separate since_dates for each type. Re-scan a wide
                # window so invoices posted out of date order (backdated) are
                # still caught and their payment status refreshed.
                if latest_fret and latest_fret[0]:
                    fret_since_date = latest_fret[0] - timedelta(days=SYNC_LOOKBACK_DAYS)
                    logger.info(f"[API-SYNC] FRET incremental sync from {fret_since_date}")

                if latest_fddq and latest_fddq[0]:
                    fddq_since_date = latest_fddq[0] - timedelta(days=SYNC_LOOKBACK_DAYS)
                    logger.info(f"[API-SYNC] FDDQ incremental sync from {fddq_since_date}")

            # Fetch FRET invoices
            phase = "fetching_fret"
            await notify("Récupération factures FRET...", 10)
            fret_invoices = await client.get_invoices("fret", since_date=fret_since_date)
            fret_total = len(fret_invoices)
            logger.info(f"[API-SYNC] Found {fret_total} FRET invoices")

            # Fetch FDDQ invoices
            phase = "fetching_fddq"
            await notify("Récupération factures FDDQ...", 20)
            fddq_invoices = await client.get_invoices("fddq", since_date=fddq_since_date)
            fddq_total = len(fddq_invoices)
            logger.info(f"[API-SYNC] Found {fddq_total} FDDQ invoices")

            total_invoices = fret_total + fddq_total
            processed = 0
            logger.info(f"[API-SYNC] Total invoices to process: {total_invoices}")

            # Process FRET invoices
            phase = "processing_fret"
            fret_processed = 0
            logger.info(f"[API-SYNC] Starting FRET processing ({len(fret_invoices)} invoices)...")
            await notify(f"Traitement {len(fret_invoices)} factures FRET...", 25)

            for idx, inv_data in enumerate(fret_invoices):
                try:
                    logger.debug(f"[API-SYNC] Processing FRET {idx+1}/{len(fret_invoices)}: {inv_data.get('invoice_number')}")
                    # Check for existing
                    query = db.query(FretInvoice).filter(
                        FretInvoice.invoice_number == inv_data["invoice_number"]
                    )
                    if user_id is not None:
                        query = query.filter(FretInvoice.user_id == user_id)
                    existing = query.first()

                    if existing:
                        # Ensure odoo_id is set (may be missing from older imports)
                        if not existing.odoo_id and inv_data.get("odoo_id"):
                            existing.odoo_id = inv_data["odoo_id"]

                        # Update status from Odoo
                        existing.odoo_status = inv_data.get("odoo_status")
                        odoo_mapped_status = inv_data.get("status") or "unpaid"
                        # Recompute effective status (payment proof overrides Odoo)
                        has_proof = db.query(PaymentProof).filter(
                            PaymentProof.invoice_type == 'fret',
                            PaymentProof.invoice_id == existing.id
                        ).first() is not None
                        if has_proof:
                            existing.status = 'paid'
                        elif odoo_mapped_status == 'paid':
                            # Odoo confirms it's paid — always trust that
                            existing.status = 'paid'
                        elif existing.status != 'paid':
                            # Only set to unpaid if not already paid
                            # (avoids race condition where sync data was fetched before payment)
                            existing.status = odoo_mapped_status

                        if inv_data.get("invoice_date"):
                            existing.invoice_date = inv_data["invoice_date"]
                        if inv_data.get("due_date"):
                            existing.due_date = inv_data["due_date"]
                        if inv_data.get("amount"):
                            existing.amount = inv_data["amount"]

                        # Check if documents (OB) are missing
                        has_documents = db.query(FretDocument).filter(
                            FretDocument.fret_invoice_id == existing.id
                        ).first() is not None

                        needs_main_pdf = _needs_main_invoice_pdf(existing.pdf_path, existing.invoice_number)

                        if needs_main_pdf or not has_documents:
                            if needs_main_pdf:
                                rendered = await client.render_portal_invoice_pdf(
                                    inv_data["odoo_id"],
                                    inv_data["invoice_number"],
                                    subfolder="fret",
                                )
                                if rendered:
                                    existing.pdf_path = rendered
                                    stats["pdfs_downloaded"] += 1
                                else:
                                    logger.warning(f"[API-SYNC] Portal render failed for FRET {inv_data['invoice_number']}")

                            # Download supplementary attachments (OB/IB, customs docs)
                            attachments = await client.download_all_attachments(
                                inv_data["odoo_id"],
                                inv_data["invoice_number"],
                                subfolder="fret"
                            )

                            main_attachment_name = pick_main_invoice_pdf(attachments, inv_data["invoice_number"])
                            for name, path in attachments.items():
                                if name == main_attachment_name:
                                    continue
                                doc_type = "OB" if "OB" in name.upper() else ("IB" if "IB" in name.upper() else "other")
                                existing_doc = db.query(FretDocument).filter(
                                    FretDocument.fret_invoice_id == existing.id,
                                    FretDocument.document_name == name
                                ).first()
                                if not existing_doc:
                                    doc = FretDocument(
                                        fret_invoice_id=existing.id,
                                        document_name=name,
                                        document_type=doc_type,
                                        pdf_path=path,
                                    )
                                    db.add(doc)
                                    stats["pdfs_downloaded"] += 1

                            stats["fret_updated"] += 1
                        else:
                            stats["fret_skipped"] += 1

                        # Parse Antelope PDF to extract exchange rate if missing
                        if existing.pdf_path and not existing.exchange_rate:
                            try:
                                parsed = PdfParser.parse_antelope_invoice(existing.pdf_path)
                                if parsed.get("exchange_rate"):
                                    existing.exchange_rate = parsed["exchange_rate"]
                                    logger.info(f"[API-SYNC] Extracted exchange_rate for {existing.invoice_number}: {parsed['exchange_rate']}")
                            except Exception as e:
                                logger.warning(f"[API-SYNC] Failed to parse Antelope PDF for {existing.invoice_number}: {e}")
                    else:
                        # Create new invoice
                        fret = FretInvoice(
                            invoice_number=inv_data["invoice_number"],
                            odoo_id=inv_data["odoo_id"],
                            invoice_date=inv_data.get("invoice_date"),
                            due_date=inv_data.get("due_date"),
                            amount=inv_data.get("amount"),
                            odoo_status=inv_data.get("odoo_status"),
                            status=inv_data.get("status") or "unpaid",
                            user_id=user_id,
                        )
                        db.add(fret)
                        db.flush()  # Get ID for documents

                        # Render the main Antelope invoice via the Odoo portal report
                        rendered = await client.render_portal_invoice_pdf(
                            inv_data["odoo_id"],
                            inv_data["invoice_number"],
                            subfolder="fret",
                        )
                        if rendered:
                            fret.pdf_path = rendered
                            stats["pdfs_downloaded"] += 1
                        else:
                            logger.warning(f"[API-SYNC] Portal render failed for FRET {inv_data['invoice_number']}")

                        # Download supplementary attachments (OB/IB, customs docs)
                        attachments = await client.download_all_attachments(
                            inv_data["odoo_id"],
                            inv_data["invoice_number"],
                            subfolder="fret"
                        )

                        main_attachment_name = pick_main_invoice_pdf(attachments, inv_data["invoice_number"])
                        for name, path in attachments.items():
                            if name == main_attachment_name:
                                continue
                            doc_type = "OB" if "OB" in name.upper() else ("IB" if "IB" in name.upper() else "other")
                            doc = FretDocument(
                                fret_invoice_id=fret.id,
                                document_name=name,
                                document_type=doc_type,
                                pdf_path=path,
                            )
                            db.add(doc)
                            stats["pdfs_downloaded"] += 1

                        # Parse Antelope PDF to extract exchange rate
                        if fret.pdf_path:
                            try:
                                parsed = PdfParser.parse_antelope_invoice(fret.pdf_path)
                                if parsed.get("exchange_rate"):
                                    fret.exchange_rate = parsed["exchange_rate"]
                                    logger.info(f"[API-SYNC] Extracted exchange_rate for {fret.invoice_number}: {parsed['exchange_rate']}")
                            except Exception as e:
                                logger.warning(f"[API-SYNC] Failed to parse Antelope PDF for {fret.invoice_number}: {e}")

                        stats["fret_new"] += 1

                except Exception as e:
                    logger.error(f"[API-SYNC] Error processing FRET {inv_data.get('invoice_number')}: {e}")
                    stats["errors"].append(f"FRET {inv_data.get('invoice_number')}: {str(e)}")

                processed += 1
                fret_processed = idx + 1
                percent = 25 + int((processed / max(total_invoices, 1)) * 35)
                await notify(f"FRET {fret_processed}/{fret_total}: {inv_data['invoice_number']}", percent)

            logger.info(f"[API-SYNC] FRET processing complete. New: {stats['fret_new']}, Updated: {stats['fret_updated']}, Skipped: {stats['fret_skipped']}")
            db.commit()

            # Process FDDQ invoices
            phase = "processing_fddq"
            fddq_processed = 0
            logger.info(f"[API-SYNC] Starting FDDQ processing ({len(fddq_invoices)} invoices)...")
            await notify(f"Traitement {len(fddq_invoices)} factures FDDQ...", 60)

            fddq_to_parse = []

            for idx, inv_data in enumerate(fddq_invoices):
                try:
                    logger.debug(f"[API-SYNC] Processing FDDQ {idx+1}/{len(fddq_invoices)}: {inv_data.get('invoice_number')}")
                    query = db.query(FddqInvoice).filter(
                        FddqInvoice.invoice_number == inv_data["invoice_number"]
                    )
                    if user_id is not None:
                        query = query.filter(FddqInvoice.user_id == user_id)
                    existing = query.first()

                    if existing:
                        # Ensure odoo_id is set (may be missing from older imports)
                        if not existing.odoo_id and inv_data.get("odoo_id"):
                            existing.odoo_id = inv_data["odoo_id"]

                        # Update status from Odoo
                        existing.odoo_status = inv_data.get("odoo_status")
                        odoo_mapped_status = inv_data.get("status") or "unpaid"
                        # Recompute effective status (payment proof overrides Odoo)
                        has_proof = db.query(PaymentProof).filter(
                            PaymentProof.invoice_type == 'fddq',
                            PaymentProof.invoice_id == existing.id
                        ).first() is not None
                        if has_proof:
                            existing.status = 'paid'
                        elif odoo_mapped_status == 'paid':
                            existing.status = 'paid'
                        elif existing.status != 'paid':
                            existing.status = odoo_mapped_status

                        if inv_data.get("invoice_date"):
                            existing.invoice_date = inv_data["invoice_date"]
                        if inv_data.get("due_date"):
                            existing.due_date = inv_data["due_date"]
                        if inv_data.get("amount"):
                            existing.amount = inv_data["amount"]

                        needs_main_pdf = _needs_main_invoice_pdf(existing.pdf_path, existing.invoice_number)

                        if needs_main_pdf or not existing.awb_number:
                            if needs_main_pdf:
                                rendered = await client.render_portal_invoice_pdf(
                                    inv_data["odoo_id"],
                                    inv_data["invoice_number"],
                                    subfolder="fddq",
                                )
                                if rendered:
                                    existing.pdf_path = rendered
                                    fddq_to_parse.append(existing)
                                    stats["pdfs_downloaded"] += 1
                                else:
                                    logger.warning(f"[API-SYNC] Portal render failed for FDDQ {inv_data['invoice_number']}")

                            # Download supplementary attachments (declaration, AWB, etc.)
                            attachments = await client.download_all_attachments(
                                inv_data["odoo_id"],
                                inv_data["invoice_number"],
                                subfolder="fddq"
                            )

                            main_attachment_name = pick_main_invoice_pdf(attachments, inv_data["invoice_number"])
                            for name, path in attachments.items():
                                if name == main_attachment_name:
                                    continue
                                doc_type = _detect_document_type(name)
                                existing_doc = db.query(FddqDocument).filter(
                                    FddqDocument.fddq_invoice_id == existing.id,
                                    FddqDocument.document_name == name
                                ).first()
                                if not existing_doc:
                                    doc = FddqDocument(
                                        fddq_invoice_id=existing.id,
                                        document_name=name,
                                        document_type=doc_type,
                                        pdf_path=path,
                                    )
                                    db.add(doc)

                            stats["fddq_updated"] += 1
                        else:
                            stats["fddq_skipped"] += 1
                    else:
                        # Create new invoice
                        fddq = FddqInvoice(
                            invoice_number=inv_data["invoice_number"],
                            odoo_id=inv_data["odoo_id"],
                            invoice_date=inv_data.get("invoice_date"),
                            due_date=inv_data.get("due_date"),
                            amount=inv_data.get("amount"),
                            odoo_status=inv_data.get("odoo_status"),
                            status=inv_data.get("status") or "unpaid",
                            user_id=user_id,
                        )
                        db.add(fddq)
                        db.flush()  # Get ID

                        # Render the main Antelope invoice via the Odoo portal report
                        rendered = await client.render_portal_invoice_pdf(
                            inv_data["odoo_id"],
                            inv_data["invoice_number"],
                            subfolder="fddq",
                        )
                        if rendered:
                            fddq.pdf_path = rendered
                            fddq_to_parse.append(fddq)
                            stats["pdfs_downloaded"] += 1
                        else:
                            logger.warning(f"[API-SYNC] Portal render failed for FDDQ {inv_data['invoice_number']}")

                        # Download supplementary attachments (declaration, AWB, etc.)
                        attachments = await client.download_all_attachments(
                            inv_data["odoo_id"],
                            inv_data["invoice_number"],
                            subfolder="fddq"
                        )

                        main_attachment_name = pick_main_invoice_pdf(attachments, inv_data["invoice_number"])
                        for name, path in attachments.items():
                            if name == main_attachment_name:
                                continue
                            doc_type = _detect_document_type(name)
                            doc = FddqDocument(
                                fddq_invoice_id=fddq.id,
                                document_name=name,
                                document_type=doc_type,
                                pdf_path=path,
                            )
                            db.add(doc)

                        stats["fddq_new"] += 1

                except Exception as e:
                    logger.error(f"[API-SYNC] Error processing FDDQ {inv_data.get('invoice_number')}: {e}")
                    stats["errors"].append(f"FDDQ {inv_data.get('invoice_number')}: {str(e)}")

                processed += 1
                fddq_processed = idx + 1
                percent = 60 + int(((processed - len(fret_invoices)) / max(len(fddq_invoices), 1)) * 20)
                await notify(f"FDDQ {fddq_processed}/{fddq_total}: {inv_data['invoice_number']}", percent)

            logger.info(f"[API-SYNC] FDDQ processing complete. New: {stats['fddq_new']}, Updated: {stats['fddq_updated']}, Skipped: {stats['fddq_skipped']}")
            db.commit()

            # Parse FDDQ PDFs to extract AWB numbers
            if fddq_to_parse:
                phase = "parsing_fddq"
                await notify(f"Parsing {len(fddq_to_parse)} factures FDDQ...", 85)
                pdf_paths = [f.pdf_path for f in fddq_to_parse if f.pdf_path]

                if pdf_paths:
                    parse_results = parse_fddq_batch(pdf_paths)

                    for fddq in fddq_to_parse:
                        if not fddq.pdf_path:
                            continue
                        result = parse_results.get(fddq.pdf_path)
                        if result and result.get("data"):
                            data = result["data"]
                            if data.get("awb_number"):
                                fddq.awb_number = data["awb_number"]
                            if data.get("total_amount") is not None:
                                fddq.amount = data["total_amount"]
                            if data.get("shipper_name"):
                                fddq.shipper_name = data["shipper_name"]
                            if data.get("consignee_name"):
                                fddq.consignee_name = data["consignee_name"]

                    db.commit()

            # Backfill odoo_id for invoices imported from PDFs that don't have one yet.
            # Without an odoo_id, we can't check payment status in Odoo.
            phase = "backfill_odoo_ids"
            await notify("Mise à jour des identifiants Odoo...", 85)
            missing_fret = db.query(FretInvoice).filter(
                FretInvoice.odoo_id.is_(None),
            )
            if user_id is not None:
                missing_fret = missing_fret.filter(FretInvoice.user_id == user_id)
            missing_fret = missing_fret.all()

            missing_fddq = db.query(FddqInvoice).filter(
                FddqInvoice.odoo_id.is_(None),
            )
            if user_id is not None:
                missing_fddq = missing_fddq.filter(FddqInvoice.user_id == user_id)
            missing_fddq = missing_fddq.all()

            all_missing = missing_fret + missing_fddq
            if all_missing:
                missing_names = [inv.invoice_number for inv in all_missing if inv.invoice_number]
                logger.info(f"[API-SYNC] Backfilling odoo_id for {len(missing_names)} invoices without Odoo IDs")
                try:
                    # Look up all missing invoice numbers in Odoo in one batch
                    odoo_lookup = await client.lookup_invoices_by_name(missing_names)
                    backfilled = 0
                    for inv in all_missing:
                        odoo_data = odoo_lookup.get(inv.invoice_number)
                        if odoo_data:
                            inv.odoo_id = odoo_data['odoo_id']
                            inv.odoo_status = odoo_data.get('odoo_status')
                            # Also update status if Odoo says it's paid
                            odoo_status = odoo_data.get('status', 'unpaid')
                            if odoo_status == 'paid':
                                inv.status = 'paid'
                            backfilled += 1
                    if backfilled:
                        db.commit()
                        logger.info(f"[API-SYNC] Backfilled odoo_id for {backfilled} invoices")
                    stats["odoo_id_backfilled"] = backfilled
                except Exception as e:
                    logger.warning(f"[API-SYNC] odoo_id backfill failed: {e}")

            # Refresh payment status for ALL unpaid invoices (not just recently-synced ones)
            # The incremental sync only fetches recent invoices by date, so older invoices
            # that get paid in Odoo would never have their status updated without this step.
            phase = "payment_status"
            await notify("Vérification statuts de paiement...", 90)
            unpaid_fret = db.query(FretInvoice).filter(
                FretInvoice.odoo_id.isnot(None),
                FretInvoice.status != 'paid',
            )
            if user_id is not None:
                unpaid_fret = unpaid_fret.filter(FretInvoice.user_id == user_id)
            unpaid_fret = unpaid_fret.all()

            unpaid_fddq = db.query(FddqInvoice).filter(
                FddqInvoice.odoo_id.isnot(None),
                FddqInvoice.status != 'paid',
            )
            if user_id is not None:
                unpaid_fddq = unpaid_fddq.filter(FddqInvoice.user_id == user_id)
            unpaid_fddq = unpaid_fddq.all()

            all_unpaid_odoo_ids = [inv.odoo_id for inv in unpaid_fret + unpaid_fddq]
            if all_unpaid_odoo_ids:
                try:
                    odoo_statuses = await client.check_payment_status(all_unpaid_odoo_ids)
                    status_updated = 0
                    for inv in unpaid_fret:
                        new_status = odoo_statuses.get(inv.odoo_id)
                        if new_status and new_status != inv.status:
                            has_proof = db.query(PaymentProof).filter(
                                PaymentProof.invoice_type == 'fret',
                                PaymentProof.invoice_id == inv.id
                            ).first() is not None
                            inv.odoo_status = new_status
                            inv.status = 'paid' if has_proof else new_status
                            status_updated += 1
                    for inv in unpaid_fddq:
                        new_status = odoo_statuses.get(inv.odoo_id)
                        if new_status and new_status != inv.status:
                            has_proof = db.query(PaymentProof).filter(
                                PaymentProof.invoice_type == 'fddq',
                                PaymentProof.invoice_id == inv.id
                            ).first() is not None
                            inv.odoo_status = new_status
                            inv.status = 'paid' if has_proof else new_status
                            status_updated += 1
                    if status_updated:
                        db.commit()
                        logger.info(f"[API-SYNC] Payment status refresh: {status_updated} invoice(s) updated out of {len(all_unpaid_odoo_ids)} checked")
                    else:
                        logger.info(f"[API-SYNC] Payment status refresh: no changes ({len(all_unpaid_odoo_ids)} checked)")
                    stats["payment_status_updated"] = status_updated
                except Exception as e:
                    logger.warning(f"[API-SYNC] Payment status refresh failed: {e}")

            # Backfill AWB from attachment filenames for FDDQs the parser
            # couldn't read. Antelope's rendered invoice uses a column layout
            # the AWB regex misses, but attachments (e.g. 1722971445_AWB.pdf)
            # embed the AWB — without it the FDDQ can't match its FRET invoice.
            fddq_missing_awb = db.query(FddqInvoice).filter(
                or_(FddqInvoice.awb_number.is_(None), FddqInvoice.awb_number == '')
            )
            if user_id is not None:
                fddq_missing_awb = fddq_missing_awb.filter(FddqInvoice.user_id == user_id)
            fddq_missing_awb = fddq_missing_awb.all()

            awb_backfilled = 0
            for fddq in fddq_missing_awb:
                doc_names = [
                    d.document_name for d in db.query(FddqDocument).filter(
                        FddqDocument.fddq_invoice_id == fddq.id
                    ).all()
                ]
                awb = _extract_awb_from_document_names(doc_names)
                if awb:
                    fddq.awb_number = awb
                    awb_backfilled += 1
            if awb_backfilled:
                db.commit()
                logger.info(f"[API-SYNC] Backfilled AWB from document names for {awb_backfilled} FDDQ(s)")

            # Run matching
            phase = "matching"
            logger.info("[API-SYNC] Starting AWB matching...")
            await notify("Matching FRET/FDDQ via AWB...", 95)
            from .matcher import InvoiceMatcher
            matcher = InvoiceMatcher(db)
            match_stats = matcher.run_matching()
            stats["matches_created"] = match_stats.get("new_matches_created", 0)
            logger.info(f"[API-SYNC] Matching complete. New matches: {stats['matches_created']}")

            await notify("Sync terminé!", 100)
            logger.info(f"[API-SYNC] api_sync_invoices complete. Stats: FRET new={stats['fret_new']}, FDDQ new={stats['fddq_new']}, matches={stats['matches_created']}")

    except Exception as e:
        logger.error(f"[API-SYNC] Error: {e}", exc_info=True)
        stats["errors"].append(str(e))
        raise

    finally:
        stats["duration_seconds"] = round(time.time() - start_time, 2)

    return stats


def _detect_document_type(filename: str) -> str:
    """Detect document type from filename."""
    name_lower = filename.lower()

    if 'declaration' in name_lower or 'ddq' in name_lower:
        return 'DECLARATION'
    elif 'awb' in name_lower:
        return 'AWB'
    elif 'invoice' in name_lower or 'facture' in name_lower:
        return 'INVOICE'
    elif '_ob' in name_lower or 'outbound' in name_lower:
        return 'OB'
    elif '_ib' in name_lower or 'inbound' in name_lower:
        return 'IB'
    else:
        return 'OTHER'


def pick_main_invoice_pdf(attachments: Dict[str, str], invoice_number: str) -> Optional[str]:
    """Identify the main invoice PDF from a dict of {attachment_name: saved_path}.

    Match strictly by invoice number — direct, then normalized (dashes /
    underscores stripped) for Odoo upgrades that change the auto-generated
    name. Never pick the first/single PDF here: attachments often contain
    supplementary docs (customs declarations, AWBs) that look nothing like the
    main invoice. When no match is found, the PDF endpoint falls back to
    rendering the invoice via Odoo's portal report.
    """
    if not attachments:
        return None

    inv_lower = invoice_number.lower()
    inv_normalized = inv_lower.replace('-', '').replace('_', '').replace(' ', '')

    for name in attachments:
        if inv_lower in name.lower():
            return name

    for name in attachments:
        normalized = name.lower().replace('-', '').replace('_', '').replace(' ', '')
        if inv_normalized in normalized:
            return name

    return None
