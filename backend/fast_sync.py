"""
Fast parallel sync module for maximum performance.
Uses concurrent downloads, parallel PDF parsing, and batch DB operations.
"""
import asyncio
import logging
import time
from concurrent.futures import ProcessPoolExecutor
from typing import List, Dict, Any, Optional, Tuple
from datetime import datetime

from .sync_manager import sync_manager

logger = logging.getLogger("fast-sync")

# Concurrency limits
MAX_CONCURRENT_DOWNLOADS = 10  # Limit concurrent PDF downloads to avoid overwhelming server
MAX_PARSE_WORKERS = None  # None = use all CPUs - 1


def check_cancel():
    """Check if cancellation was requested and raise if so."""
    if sync_manager.is_cancel_requested():
        raise asyncio.CancelledError("Sync cancelled by user")


async def download_pdf_with_semaphore(
    client,
    semaphore: asyncio.Semaphore,
    download_func,
    *args,
    **kwargs
) -> Optional[str]:
    """Download a PDF with semaphore to limit concurrency."""
    check_cancel()  # Check before starting download
    async with semaphore:
        try:
            return await download_func(*args, **kwargs)
        except asyncio.CancelledError:
            raise  # Re-raise cancellation
        except Exception as e:
            logger.error(f"PDF download error: {e}")
            return None


async def fetch_all_invoices_concurrent(client) -> Tuple[List[Dict], List[Dict]]:
    """Fetch FRET and FDDQ invoice lists sequentially (Playwright can't handle concurrent navigation)."""
    logger.info("[FETCH] Récupération des listes de factures...")
    start = time.time()

    check_cancel()  # Check before starting

    # Must be sequential - Playwright can't navigate to multiple pages at once
    logger.info("[FETCH] Chargement liste FRET...")
    fret_invoices = await client.get_invoices_list("fret")
    logger.info(f"[FETCH] {len(fret_invoices)} factures FRET trouvées")

    check_cancel()  # Check between operations

    logger.info("[FETCH] Chargement liste FDDQ...")
    fddq_invoices = await client.get_invoices_list("fddq")
    logger.info(f"[FETCH] {len(fddq_invoices)} factures FDDQ trouvées")

    elapsed = time.time() - start
    logger.info(f"[FETCH] Total: {len(fret_invoices)} FRET + {len(fddq_invoices)} FDDQ en {elapsed:.2f}s")

    return fret_invoices, fddq_invoices


async def download_pdfs_concurrent(
    client,
    download_tasks: List[Dict[str, Any]],
    progress_callback=None
) -> Dict[str, str]:
    """
    Download multiple PDFs concurrently with semaphore limiting.

    Args:
        client: OdooClient instance
        download_tasks: List of dicts with 'key', 'func', 'args' for each download
        progress_callback: Optional async callback(completed, total) for progress updates

    Returns:
        Dict mapping task key -> downloaded file path (or None if failed)
    """
    semaphore = asyncio.Semaphore(MAX_CONCURRENT_DOWNLOADS)
    results = {}
    total = len(download_tasks)
    completed = 0

    async def download_one(task: Dict) -> Tuple[str, Optional[str]]:
        nonlocal completed
        key = task["key"]
        func = task["func"]
        args = task.get("args", [])
        kwargs = task.get("kwargs", {})

        # Log what we're downloading
        if key.startswith("fret:"):
            logger.info(f"[DL] Facture FRET #{args[1] if len(args) > 1 else key}...")
        elif key.startswith("fddq:"):
            logger.info(f"[DL] Facture FDDQ #{args[1] if len(args) > 1 else key}...")
        elif key.startswith("doc:"):
            doc_name = args[1] if len(args) > 1 else key
            logger.info(f"[DL] Document {doc_name}...")

        path = await download_pdf_with_semaphore(client, semaphore, func, *args, **kwargs)

        completed += 1
        if progress_callback:
            await progress_callback(completed, total)

        if path:
            logger.debug(f"[DL] OK: {key} -> {path}")
        else:
            logger.warning(f"[DL] ÉCHEC: {key}")

        return key, path

    # Create all download tasks
    tasks = [download_one(t) for t in download_tasks]

    # Execute all concurrently (semaphore limits actual concurrent downloads)
    task_results = await asyncio.gather(*tasks, return_exceptions=True)

    for result in task_results:
        if isinstance(result, Exception):
            logger.error(f"Download task error: {result}")
            continue
        key, path = result
        results[key] = path

    return results


def parse_pdfs_parallel(
    pdf_paths: List[str],
    parser_type: str = "fddq"
) -> Dict[str, Dict]:
    """
    Parse multiple PDFs in parallel using multiprocessing.

    Args:
        pdf_paths: List of PDF file paths
        parser_type: 'fddq', 'antelope', or 'ob'

    Returns:
        Dict mapping path -> parsed data
    """
    if not pdf_paths:
        return {}

    from .parallel_parser import parse_fddq_batch, parse_antelope_batch, parse_ob_batch

    if parser_type == "fddq":
        return parse_fddq_batch(pdf_paths)
    elif parser_type == "antelope":
        return parse_antelope_batch(pdf_paths)
    elif parser_type == "ob":
        return parse_ob_batch(pdf_paths)
    else:
        raise ValueError(f"Unknown parser type: {parser_type}")


async def fast_sync_fret(
    client,
    db,
    fret_invoices: List[Dict],
    progress_callback=None
) -> Dict[str, Any]:
    """
    Fast sync for FRET invoices with concurrent downloads and parallel parsing.
    """
    from .models import FretInvoice, FretDocument
    from .pdf_parser import PdfParser

    check_cancel()  # Check at start

    stats = {
        "new": 0,
        "updated": 0,
        "pdfs_downloaded": 0,
        "documents_downloaded": 0,
        "errors": [],
        "cancelled": False
    }

    # Phase 1: Create/update invoice records and collect download tasks
    download_tasks = []
    invoice_map = {}  # odoo_id -> FretInvoice

    for idx, inv_data in enumerate(fret_invoices):
        # Check for cancellation every 10 invoices
        if idx % 10 == 0:
            check_cancel()
        existing = db.query(FretInvoice).filter(
            FretInvoice.invoice_number == inv_data["invoice_number"]
        ).first()

        if existing:
            existing.odoo_status = inv_data.get("status")
            if inv_data.get("amount"):
                existing.amount = inv_data.get("amount")
            if inv_data.get("invoice_date"):
                existing.invoice_date = inv_data.get("invoice_date")
            if inv_data.get("due_date"):
                existing.due_date = inv_data.get("due_date")
            stats["updated"] += 1
            invoice_map[inv_data.get("odoo_id")] = existing
        else:
            fret = FretInvoice(
                invoice_number=inv_data["invoice_number"],
                odoo_id=inv_data.get("odoo_id"),
                invoice_date=inv_data.get("invoice_date"),
                due_date=inv_data.get("due_date"),
                amount=inv_data.get("amount"),
                odoo_status=inv_data.get("status"),
                status=inv_data.get("status") or "unpaid",
            )
            db.add(fret)
            stats["new"] += 1
            invoice_map[inv_data.get("odoo_id")] = fret

    db.commit()

    # Refresh all new invoices to get IDs
    for fret in invoice_map.values():
        db.refresh(fret)

    # Phase 2: Fetch all invoice details concurrently
    logger.info(f"Fetching details for {len([i for i in fret_invoices if i.get('odoo_id')])} FRET invoices...")

    async def fetch_details(odoo_id):
        try:
            return odoo_id, await client.get_invoice_details(odoo_id)
        except Exception as e:
            logger.error(f"Error fetching details for {odoo_id}: {e}")
            return odoo_id, None

    detail_tasks = [
        fetch_details(inv_data["odoo_id"])
        for inv_data in fret_invoices
        if inv_data.get("odoo_id")
    ]

    detail_results = await asyncio.gather(*detail_tasks)

    # Phase 3: Collect all PDF download tasks
    for odoo_id, details in detail_results:
        if not details:
            continue

        fret = invoice_map.get(odoo_id)
        if not fret:
            continue

        # Update invoice with details
        if details.get("sequence_number"):
            fret.sequence_number = details["sequence_number"]
        if details.get("amount_total"):
            fret.amount = details["amount_total"]
        if details.get("partner_name"):
            fret.partner_name = details["partner_name"]

        # Queue invoice PDF download
        inv_number = fret.invoice_number
        download_tasks.append({
            "key": f"fret:{odoo_id}",
            "func": client.download_invoice_pdf,
            "args": [odoo_id, inv_number]
        })

        # Queue document PDF downloads
        for doc_data in details.get("documents", []):
            # Create document record
            doc = FretDocument(
                fret_invoice_id=fret.id,
                document_name=doc_data["name"],
                document_type=doc_data["type"],
            )
            db.add(doc)
            db.flush()

            download_tasks.append({
                "key": f"doc:{doc.id}",
                "func": client.download_pdf,
                "args": [doc_data["url"], doc_data["name"], f"fret/{inv_number}"]
            })

    db.commit()

    # Phase 4: Download all PDFs concurrently
    logger.info(f"Downloading {len(download_tasks)} PDFs concurrently...")
    start = time.time()

    pdf_results = await download_pdfs_concurrent(client, download_tasks, progress_callback)

    elapsed = time.time() - start
    logger.info(f"Downloaded {len(pdf_results)} PDFs in {elapsed:.2f}s")

    # Phase 5: Update records with PDF paths
    for key, path in pdf_results.items():
        if not path:
            continue

        if key.startswith("fret:"):
            odoo_id = int(key.split(":")[1])
            fret = invoice_map.get(odoo_id)
            if fret:
                fret.pdf_path = path
                stats["pdfs_downloaded"] += 1
        elif key.startswith("doc:"):
            doc_id = int(key.split(":")[1])
            doc = db.query(FretDocument).filter(FretDocument.id == doc_id).first()
            if doc:
                doc.pdf_path = path
                stats["documents_downloaded"] += 1

    db.commit()

    # Phase 6: Parse OB documents in parallel
    ob_docs = db.query(FretDocument).filter(
        FretDocument.pdf_path.isnot(None),
        FretDocument.parsed == False
    ).all()

    if ob_docs:
        logger.info(f"[PARSE] Parsing {len(ob_docs)} documents OB/IB...")
        ob_paths = [doc.pdf_path for doc in ob_docs]
        parse_results = parse_pdfs_parallel(ob_paths, "ob")

        from .matcher import InvoiceMatcher
        matcher = InvoiceMatcher(db)

        parsed_count = 0
        for doc in ob_docs:
            result = parse_results.get(doc.pdf_path)
            if result and result.get("data"):
                data = result["data"]
                awb_count = len(data.get("awb_entries", []))
                logger.info(f"[PARSE] {doc.document_name}: {awb_count} AWB trouvés")
                # Store parsed AWB entries
                matcher.store_ob_awb_entries(doc, data)
                doc.parsed = True
                parsed_count += 1
            else:
                logger.warning(f"[PARSE] {doc.document_name}: Pas de données extraites")

        db.commit()
        logger.info(f"[PARSE] {parsed_count}/{len(ob_docs)} documents OB/IB parsés avec succès")

    return stats


async def fast_sync_fddq(
    client,
    db,
    fddq_invoices: List[Dict],
    progress_callback=None
) -> Dict[str, Any]:
    """
    Fast sync for FDDQ invoices with concurrent downloads and parallel parsing.
    """
    from .models import FddqInvoice

    check_cancel()  # Check at start

    stats = {
        "new": 0,
        "updated": 0,
        "pdfs_downloaded": 0,
        "errors": [],
        "cancelled": False
    }

    # Phase 1: Create/update invoice records
    download_tasks = []
    invoice_map = {}  # odoo_id -> FddqInvoice

    for idx, inv_data in enumerate(fddq_invoices):
        # Check for cancellation every 10 invoices
        if idx % 10 == 0:
            check_cancel()
        existing = db.query(FddqInvoice).filter(
            FddqInvoice.invoice_number == inv_data["invoice_number"]
        ).first()

        if existing:
            existing.odoo_status = inv_data.get("status")
            if inv_data.get("amount"):
                existing.amount = inv_data.get("amount")
            if inv_data.get("invoice_date"):
                existing.invoice_date = inv_data.get("invoice_date")
            if inv_data.get("due_date"):
                existing.due_date = inv_data.get("due_date")
            stats["updated"] += 1
            invoice_map[inv_data.get("odoo_id")] = existing
        else:
            fddq = FddqInvoice(
                invoice_number=inv_data["invoice_number"],
                odoo_id=inv_data.get("odoo_id"),
                invoice_date=inv_data.get("invoice_date"),
                due_date=inv_data.get("due_date"),
                amount=inv_data.get("amount"),
                odoo_status=inv_data.get("status"),
                status=inv_data.get("status") or "unpaid",
            )
            db.add(fddq)
            stats["new"] += 1
            invoice_map[inv_data.get("odoo_id")] = fddq

    db.commit()

    # Refresh to get IDs
    for fddq in invoice_map.values():
        db.refresh(fddq)

    # Phase 2: Fetch details and queue downloads concurrently
    async def fetch_and_queue(odoo_id):
        try:
            details = await client.get_invoice_details(odoo_id)
            return odoo_id, details
        except Exception as e:
            return odoo_id, None

    detail_tasks = [
        fetch_and_queue(inv_data["odoo_id"])
        for inv_data in fddq_invoices
        if inv_data.get("odoo_id")
    ]

    detail_results = await asyncio.gather(*detail_tasks)

    # Collect PDF download tasks
    for odoo_id, details in detail_results:
        if not details:
            continue

        fddq = invoice_map.get(odoo_id)
        if not fddq:
            continue

        # Update with details
        if details.get("amount_total"):
            fddq.amount = details["amount_total"]
        if details.get("partner_name"):
            fddq.partner_name = details["partner_name"]
        if details.get("payment_link"):
            fddq.payment_link = details["payment_link"]

        # Queue PDF download
        download_tasks.append({
            "key": f"fddq:{odoo_id}",
            "func": client.download_invoice_pdf,
            "args": [odoo_id, fddq.invoice_number]
        })

    db.commit()

    # Phase 3: Download all PDFs concurrently
    if download_tasks:
        logger.info(f"Downloading {len(download_tasks)} FDDQ PDFs concurrently...")
        pdf_results = await download_pdfs_concurrent(client, download_tasks, progress_callback)

        # Update records with paths
        for key, path in pdf_results.items():
            if not path:
                continue
            odoo_id = int(key.split(":")[1])
            fddq = invoice_map.get(odoo_id)
            if fddq:
                fddq.pdf_path = path
                stats["pdfs_downloaded"] += 1

        db.commit()

    # Phase 4: Parse all FDDQ PDFs in parallel to extract AWB numbers
    fddqs_with_pdf = db.query(FddqInvoice).filter(
        FddqInvoice.pdf_path.isnot(None),
        FddqInvoice.awb_number.is_(None)
    ).all()

    if fddqs_with_pdf:
        logger.info(f"[PARSE] Parsing {len(fddqs_with_pdf)} factures FDDQ...")
        pdf_paths = [f.pdf_path for f in fddqs_with_pdf]
        parse_results = parse_pdfs_parallel(pdf_paths, "fddq")

        parsed_count = 0
        for fddq in fddqs_with_pdf:
            result = parse_results.get(fddq.pdf_path)
            if result and result.get("data"):
                data = result["data"]
                if data.get("awb_number"):
                    fddq.awb_number = data["awb_number"]
                if data.get("ddq_reference"):
                    fddq.ddq_reference = data["ddq_reference"]
                if data.get("total_amount") is not None:
                    fddq.amount = data["total_amount"]
                if data.get("customs_value"):
                    fddq.customs_value = data["customs_value"]
                logger.info(f"[PARSE] FDDQ {fddq.invoice_number}: AWB={data.get('awb_number')}, Montant={data.get('total_amount')}€")
                parsed_count += 1
            else:
                logger.warning(f"[PARSE] FDDQ {fddq.invoice_number}: Pas de données extraites")

        db.commit()
        logger.info(f"[PARSE] {parsed_count}/{len(fddqs_with_pdf)} FDDQ parsées avec succès")

    return stats
