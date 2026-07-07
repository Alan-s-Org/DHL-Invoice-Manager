"""
Fast parallel sync module for maximum performance.
Uses concurrent downloads, parallel PDF parsing, and batch DB operations.
"""
import asyncio
import logging
import time
import traceback
from concurrent.futures import ProcessPoolExecutor
from typing import List, Dict, Any, Optional, Tuple
from datetime import datetime

from .sync_manager import sync_manager
from .api_sync import _needs_main_invoice_pdf

logger = logging.getLogger("fast-sync")

# Concurrency limits
MAX_CONCURRENT_DOWNLOADS = 10  # Limit concurrent PDF downloads to avoid overwhelming server
MAX_PARSE_WORKERS = None  # None = use all CPUs - 1

# Timeouts
DOWNLOAD_TIMEOUT = 120  # 2 minutes per download
DETAIL_FETCH_TIMEOUT = 60  # 1 minute per detail fetch


def check_cancel():
    """Check if cancellation was requested and raise if so."""
    if sync_manager.is_cancel_requested():
        logger.info("[CANCEL] Sync cancellation requested")
        raise asyncio.CancelledError("Sync cancelled by user")


async def download_pdf_with_semaphore(
    client,
    semaphore: asyncio.Semaphore,
    download_func,
    *args,
    **kwargs
) -> Optional[str]:
    """Download a PDF with semaphore to limit concurrency and timeout."""
    check_cancel()  # Check before starting download
    async with semaphore:
        try:
            # Add timeout to prevent hanging downloads
            return await asyncio.wait_for(
                download_func(*args, **kwargs),
                timeout=DOWNLOAD_TIMEOUT
            )
        except asyncio.TimeoutError:
            logger.error(f"[TIMEOUT] PDF download timed out after {DOWNLOAD_TIMEOUT}s: {args}")
            return None
        except asyncio.CancelledError:
            logger.info("[CANCEL] PDF download cancelled")
            raise  # Re-raise cancellation
        except Exception as e:
            logger.error(f"[ERROR] PDF download failed: {e}\n{traceback.format_exc()}")
            return None


async def fetch_all_invoices_concurrent(
    client,
    quick_mode: bool = False,
    max_pages: int = None,
    fret_existing_check: callable = None,
    fddq_existing_check: callable = None
) -> Tuple[List[Dict], List[Dict]]:
    """
    Fetch FRET and FDDQ invoice lists sequentially.

    Args:
        client: Odoo API client instance
        quick_mode: If True, only fetch first page of each type (fastest option)
        max_pages: Maximum number of pages to fetch per type (None = all)
        fret_existing_check: Optional callback(invoice_number) -> bool for incremental FRET sync
        fddq_existing_check: Optional callback(invoice_number) -> bool for incremental FDDQ sync

    Returns:
        Tuple of (fret_invoices, fddq_invoices)
    """
    incremental = fret_existing_check is not None or fddq_existing_check is not None
    mode_str = "incremental" if incremental else ("quick (1 page)" if quick_mode else (f"limited ({max_pages} pages)" if max_pages else "full"))
    logger.info(f"[FETCH] Récupération des listes de factures (mode: {mode_str})...")
    start = time.time()

    check_cancel()  # Check before starting

    logger.info("[FETCH] Chargement liste FRET...")
    fret_invoices = await client.get_invoices_list(
        "fret",
        max_pages=max_pages,
        quick_mode=quick_mode,
        existing_check=fret_existing_check
    )
    logger.info(f"[FETCH] {len(fret_invoices)} factures FRET trouvées")

    check_cancel()  # Check between operations

    logger.info("[FETCH] Chargement liste FDDQ...")
    fddq_invoices = await client.get_invoices_list(
        "fddq",
        max_pages=max_pages,
        quick_mode=quick_mode,
        existing_check=fddq_existing_check
    )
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
        client: Odoo API client instance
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
    progress_callback=None,
    user_id: int = None
) -> Dict[str, Any]:
    """
    Fast sync for FRET invoices with concurrent downloads and parallel parsing.
    OPTIMIZED: Skip existing invoices that already have PDFs.
    Now with real-time progress callbacks!

    Args:
        user_id: User ID for multi-tenant mode. When provided, invoices are
                 filtered and created with this user_id to prevent duplicates.
    """
    from .models import FretInvoice, FretDocument
    from .pdf_parser import PdfParser

    check_cancel()  # Check at start

    total_invoices = len(fret_invoices)
    stats = {
        "new": 0,
        "updated": 0,
        "skipped": 0,
        "pdfs_downloaded": 0,
        "documents_downloaded": 0,
        "pdfs_needed": 0,
        "errors": [],
        "cancelled": False,
        "current_item": "",
        "current_action": "Analyse factures"
    }

    async def notify_progress(processed: int):
        """Send progress update if callback provided."""
        if progress_callback:
            await progress_callback(processed, total_invoices, stats)

    # Phase 1: Identify new vs existing invoices
    download_tasks = []
    new_invoice_map = {}  # odoo_id -> FretInvoice (only NEW invoices)
    needs_pdf_map = {}    # odoo_id -> FretInvoice (existing but missing PDF)

    stats["current_action"] = "Analyse factures existantes"
    for idx, inv_data in enumerate(fret_invoices):
        # Check for cancellation every 10 invoices
        if idx % 10 == 0:
            check_cancel()
            stats["current_item"] = inv_data.get("invoice_number", "")
            await notify_progress(idx)

        # Query by both invoice_number and user_id to properly handle multi-tenant
        query = db.query(FretInvoice).filter(
            FretInvoice.invoice_number == inv_data["invoice_number"]
        )
        if user_id is not None:
            query = query.filter(FretInvoice.user_id == user_id)
        existing = query.first()

        if existing:
            # Backfill odoo_id if missing
            if not existing.odoo_id and inv_data.get("odoo_id"):
                existing.odoo_id = inv_data["odoo_id"]
            # Update status from Odoo
            existing.odoo_status = inv_data.get("status")
            odoo_mapped_status = inv_data.get("status") or "unpaid"
            if odoo_mapped_status == 'paid':
                existing.status = 'paid'
            elif existing.status != 'paid':
                existing.status = odoo_mapped_status
            if inv_data.get("invoice_date"):
                existing.invoice_date = inv_data.get("invoice_date")
            if inv_data.get("due_date"):
                existing.due_date = inv_data.get("due_date")

            # Check if we need to fetch details (missing PDF or amount)
            if not existing.pdf_path or not existing.amount:
                needs_pdf_map[inv_data.get("odoo_id")] = existing
                stats["updated"] += 1
            else:
                stats["skipped"] += 1
        else:
            # New invoice - need full details
            fret = FretInvoice(
                invoice_number=inv_data["invoice_number"],
                odoo_id=inv_data.get("odoo_id"),
                invoice_date=inv_data.get("invoice_date"),
                due_date=inv_data.get("due_date"),
                amount=inv_data.get("amount"),
                odoo_status=inv_data.get("status"),
                status=inv_data.get("status") or "unpaid",
                user_id=user_id,
            )
            db.add(fret)
            stats["new"] += 1
            new_invoice_map[inv_data.get("odoo_id")] = fret

    db.commit()
    await notify_progress(total_invoices)  # Finished phase 1

    # Refresh new invoices to get IDs
    for fret in new_invoice_map.values():
        db.refresh(fret)

    # Combine maps for detail fetching (only new + needs PDF)
    invoices_to_fetch = {**new_invoice_map, **needs_pdf_map}

    if not invoices_to_fetch:
        logger.info(f"[FRET] Toutes les {stats['skipped']} factures existantes ont deja leurs PDFs - rien a faire")
        return stats

    # Phase 2: Fetch details CONCURRENTLY using multiple pages
    logger.info(f"[FRET] Fetching details for {len(invoices_to_fetch)} invoices CONCURRENTLY ({stats['new']} new, {len(needs_pdf_map)} need PDF)... Skipping {stats['skipped']} complete invoices.")

    stats["current_action"] = "Récupération détails factures"
    await notify_progress(total_invoices)

    # Use concurrent detail fetching with multiple pages
    odoo_ids_to_fetch = [oid for oid in invoices_to_fetch.keys() if oid]

    async def detail_progress_callback(completed: int, total: int):
        stats["current_action"] = f"Détails {completed}/{total}"
        await notify_progress(total_invoices)

    detail_results_map = await client.get_invoice_details_concurrent(
        odoo_ids_to_fetch,
        progress_callback=detail_progress_callback
    )

    # Convert to list of tuples for compatibility with existing code
    detail_results = [(odoo_id, details) for odoo_id, details in detail_results_map.items()]
    logger.info(f"[FRET] Fetched details for {len(detail_results)} invoices")

    # Phase 3: Collect PDF download tasks (only for invoices that need them)
    for odoo_id, details in detail_results:
        if not details:
            continue

        fret = invoices_to_fetch.get(odoo_id)
        if not fret:
            continue

        # Update invoice with details
        if details.get("sequence_number"):
            fret.sequence_number = details["sequence_number"]
        if details.get("amount_total"):
            fret.amount = details["amount_total"]
        if details.get("partner_name"):
            fret.partner_name = details["partner_name"]

        # Queue invoice PDF render only if missing/stale on disk. The portal
        # report is the source of truth — relying on attachments wrongly picked
        # supplementary docs (declarations, AWBs) on Antelope's upgraded Odoo.
        if _needs_main_invoice_pdf(fret.pdf_path, fret.invoice_number):
            inv_number = fret.invoice_number
            download_tasks.append({
                "key": f"fret:{odoo_id}",
                "func": client.render_portal_invoice_pdf,
                "args": [odoo_id, inv_number, "fret"]
            })

            # Queue document PDF downloads (only for invoices we're downloading)
            for doc_data in details.get("documents", []):
                # Check if document already exists
                existing_doc = db.query(FretDocument).filter(
                    FretDocument.fret_invoice_id == fret.id,
                    FretDocument.document_name == doc_data["name"]
                ).first()

                if existing_doc and existing_doc.pdf_path:
                    continue  # Skip existing documents with PDFs

                if not existing_doc:
                    doc = FretDocument(
                        fret_invoice_id=fret.id,
                        document_name=doc_data["name"],
                        document_type=doc_data["type"],
                    )
                    db.add(doc)
                    db.flush()
                else:
                    doc = existing_doc

                download_tasks.append({
                    "key": f"doc:{doc.id}",
                    "func": client.download_pdf,
                    "args": [doc_data["url"], doc_data["name"], f"fret/{fret.invoice_number}"]
                })

    db.commit()

    # Phase 4: Download all PDFs concurrently
    stats["pdfs_needed"] = len(download_tasks)
    stats["current_action"] = "Téléchargement PDFs"
    await notify_progress(total_invoices)

    logger.info(f"Downloading {len(download_tasks)} PDFs concurrently...")
    start = time.time()

    # Create download progress wrapper
    async def download_progress_wrapper(completed: int, total: int):
        stats["pdfs_downloaded"] = completed
        stats["current_action"] = f"Téléchargement {completed}/{total}"
        await notify_progress(total_invoices)

    pdf_results = await download_pdfs_concurrent(client, download_tasks, download_progress_wrapper)

    elapsed = time.time() - start
    logger.info(f"Downloaded {len(pdf_results)} PDFs in {elapsed:.2f}s")

    # Phase 5: Update records with PDF paths
    stats["current_action"] = "Mise à jour base de données"
    stats["pdfs_downloaded"] = 0  # Reset for accurate count
    for key, path in pdf_results.items():
        if not path:
            continue

        if key.startswith("fret:"):
            odoo_id = int(key.split(":")[1])
            fret = invoices_to_fetch.get(odoo_id)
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

    # Phase 7: Update addresses for ALL parsed OB documents
    # This ensures addresses are always up-to-date even after parser improvements
    all_ob_docs = db.query(FretDocument).filter(
        FretDocument.pdf_path.isnot(None),
        FretDocument.parsed == True
    ).all()

    if all_ob_docs:
        logger.info(f"[ADDR] Updating addresses for {len(all_ob_docs)} parsed OB/IB documents...")
        all_ob_paths = [doc.pdf_path for doc in all_ob_docs]
        addr_parse_results = parse_pdfs_parallel(all_ob_paths, "ob")

        from .matcher import InvoiceMatcher
        matcher = InvoiceMatcher(db)

        addr_updated = 0
        for doc in all_ob_docs:
            result = addr_parse_results.get(doc.pdf_path)
            if result and result.get("data"):
                data = result["data"]
                # store_ob_awb_entries now updates addresses for existing entries
                matcher.store_ob_awb_entries(doc, data)
                addr_updated += 1

        db.commit()
        logger.info(f"[ADDR] Updated addresses for {addr_updated}/{len(all_ob_docs)} documents")

    return stats


async def fast_sync_fddq(
    client,
    db,
    fddq_invoices: List[Dict],
    progress_callback=None,
    user_id: int = None
) -> Dict[str, Any]:
    """
    Fast sync for FDDQ invoices with concurrent downloads and parallel parsing.
    OPTIMIZED: Skip existing invoices that already have PDFs and AWB.
    Downloads attached documents (declaration, invoice PDFs).
    Now with real-time progress callbacks!

    Args:
        user_id: User ID for multi-tenant mode. When provided, invoices are
                 filtered and created with this user_id to prevent duplicates.
    """
    from .models import FddqInvoice, FddqDocument

    check_cancel()  # Check at start

    total_invoices = len(fddq_invoices)
    stats = {
        "new": 0,
        "updated": 0,
        "skipped": 0,
        "pdfs_downloaded": 0,
        "documents_downloaded": 0,
        "pdfs_needed": 0,
        "errors": [],
        "cancelled": False,
        "current_item": "",
        "current_action": "Analyse factures"
    }

    async def notify_progress(processed: int):
        """Send progress update if callback provided."""
        if progress_callback:
            await progress_callback(processed, total_invoices, stats)

    # Phase 1: Identify new vs existing invoices
    download_tasks = []
    new_invoice_map = {}  # odoo_id -> FddqInvoice (only NEW invoices)
    needs_data_map = {}   # odoo_id -> FddqInvoice (existing but missing PDF/AWB)

    stats["current_action"] = "Analyse factures existantes"
    for idx, inv_data in enumerate(fddq_invoices):
        # Check for cancellation every 10 invoices
        if idx % 10 == 0:
            check_cancel()
            stats["current_item"] = inv_data.get("invoice_number", "")
            await notify_progress(idx)

        # Query by both invoice_number and user_id to properly handle multi-tenant
        query = db.query(FddqInvoice).filter(
            FddqInvoice.invoice_number == inv_data["invoice_number"]
        )
        if user_id is not None:
            query = query.filter(FddqInvoice.user_id == user_id)
        existing = query.first()

        if existing:
            # Backfill odoo_id if missing
            if not existing.odoo_id and inv_data.get("odoo_id"):
                existing.odoo_id = inv_data["odoo_id"]
            # Update status from Odoo
            existing.odoo_status = inv_data.get("status")
            odoo_mapped_status = inv_data.get("status") or "unpaid"
            if odoo_mapped_status == 'paid':
                existing.status = 'paid'
            elif existing.status != 'paid':
                existing.status = odoo_mapped_status
            if inv_data.get("invoice_date"):
                existing.invoice_date = inv_data.get("invoice_date")
            if inv_data.get("due_date"):
                existing.due_date = inv_data.get("due_date")

            # Check if we need to fetch details (missing PDF, AWB, amount, or documents)
            # Check for documents WITH pdf_path (downloaded), not just existing records
            has_downloaded_documents = db.query(FddqDocument).filter(
                FddqDocument.fddq_invoice_id == existing.id,
                FddqDocument.pdf_path.isnot(None)
            ).count() > 0

            if not existing.pdf_path or not existing.awb_number or not existing.amount or not has_downloaded_documents:
                needs_data_map[inv_data.get("odoo_id")] = existing
                stats["updated"] += 1
            else:
                stats["skipped"] += 1
        else:
            # New invoice - need full details
            fddq = FddqInvoice(
                invoice_number=inv_data["invoice_number"],
                odoo_id=inv_data.get("odoo_id"),
                invoice_date=inv_data.get("invoice_date"),
                due_date=inv_data.get("due_date"),
                amount=inv_data.get("amount"),
                odoo_status=inv_data.get("status"),
                status=inv_data.get("status") or "unpaid",
                user_id=user_id,
            )
            db.add(fddq)
            stats["new"] += 1
            new_invoice_map[inv_data.get("odoo_id")] = fddq

    db.commit()
    await notify_progress(total_invoices)  # Finished phase 1

    # Refresh new invoices to get IDs
    for fddq in new_invoice_map.values():
        db.refresh(fddq)

    # Combine maps for detail fetching (only new + needs data)
    invoices_to_fetch = {**new_invoice_map, **needs_data_map}

    if not invoices_to_fetch:
        logger.info(f"[FDDQ] Toutes les {stats['skipped']} factures existantes sont completes - rien a faire")
        return stats

    # Phase 2: Fetch details CONCURRENTLY using multiple pages
    logger.info(f"[FDDQ] Fetching details for {len(invoices_to_fetch)} invoices CONCURRENTLY ({stats['new']} new, {len(needs_data_map)} need data)... Skipping {stats['skipped']} complete invoices.")

    stats["current_action"] = "Récupération détails factures"
    await notify_progress(total_invoices)

    # Use concurrent detail fetching with multiple pages
    odoo_ids_to_fetch = [oid for oid in invoices_to_fetch.keys() if oid]

    async def detail_progress_callback(completed: int, total: int):
        stats["current_action"] = f"Détails {completed}/{total}"
        await notify_progress(total_invoices)

    detail_results_map = await client.get_invoice_details_concurrent(
        odoo_ids_to_fetch,
        progress_callback=detail_progress_callback
    )

    # Convert to list of tuples for compatibility with existing code
    detail_results = [(odoo_id, details) for odoo_id, details in detail_results_map.items()]
    logger.info(f"[FDDQ] Fetched details for {len(detail_results)} invoices")

    # Collect PDF download tasks (only for invoices that need them)
    for odoo_id, details in detail_results:
        if not details:
            continue

        fddq = invoices_to_fetch.get(odoo_id)
        if not fddq:
            continue

        # Update with details
        if details.get("amount_total"):
            fddq.amount = details["amount_total"]
        if details.get("partner_name"):
            fddq.partner_name = details["partner_name"]
        if details.get("payment_link"):
            fddq.payment_link = details["payment_link"]

        # Queue main invoice render only if missing/stale on disk.
        if _needs_main_invoice_pdf(fddq.pdf_path, fddq.invoice_number):
            download_tasks.append({
                "key": f"fddq:{odoo_id}",
                "func": client.render_portal_invoice_pdf,
                "args": [odoo_id, fddq.invoice_number, "fddq"]
            })

        # Queue attached documents (all FDDQ documents except OB/IB which are FRET-specific)
        docs_list = details.get("documents", [])
        logger.info(f"[FDDQ] Invoice {fddq.invoice_number} has {len(docs_list)} attached documents from Odoo")
        for doc_data in docs_list:
            doc_type = doc_data.get("type", "OTHER")
            logger.info(f"[FDDQ] Document: {doc_data.get('name')} (type={doc_type})")
            # Skip OB/IB documents which are FRET-specific
            if doc_type in ("OB", "IB"):
                logger.info(f"[FDDQ] Skipping OB/IB document: {doc_data.get('name')}")
                continue

            # Check if document already exists
            existing_doc = db.query(FddqDocument).filter(
                FddqDocument.fddq_invoice_id == fddq.id,
                FddqDocument.document_name == doc_data["name"]
            ).first()

            if existing_doc and existing_doc.pdf_path:
                continue  # Skip existing documents with PDFs

            if not existing_doc:
                doc = FddqDocument(
                    fddq_invoice_id=fddq.id,
                    document_name=doc_data["name"],
                    document_type=doc_type,
                )
                db.add(doc)
                db.flush()
            else:
                doc = existing_doc

            download_tasks.append({
                "key": f"fddq_doc:{doc.id}",
                "func": client.download_pdf,
                "args": [doc_data["url"], doc_data["name"], f"fddq/{fddq.invoice_number}"]
            })

    db.commit()

    # Phase 3: Download all PDFs concurrently
    stats["pdfs_needed"] = len(download_tasks)
    stats["current_action"] = "Téléchargement PDFs"
    await notify_progress(total_invoices)

    if download_tasks:
        logger.info(f"Downloading {len(download_tasks)} FDDQ PDFs and documents concurrently...")

        # Create download progress wrapper
        async def download_progress_wrapper(completed: int, total: int):
            stats["pdfs_downloaded"] = completed
            stats["current_action"] = f"Téléchargement {completed}/{total}"
            await notify_progress(total_invoices)

        pdf_results = await download_pdfs_concurrent(client, download_tasks, download_progress_wrapper)

        # Update records with paths
        stats["current_action"] = "Mise à jour base de données"
        stats["pdfs_downloaded"] = 0  # Reset for accurate count
        for key, path in pdf_results.items():
            if not path:
                continue

            if key.startswith("fddq:"):
                # Main invoice PDF
                odoo_id = int(key.split(":")[1])
                fddq = invoices_to_fetch.get(odoo_id)
                if fddq:
                    fddq.pdf_path = path
                    stats["pdfs_downloaded"] += 1
            elif key.startswith("fddq_doc:"):
                # Attached document (declaration or invoice)
                doc_id = int(key.split(":")[1])
                doc = db.query(FddqDocument).filter(FddqDocument.id == doc_id).first()
                if doc:
                    doc.pdf_path = path
                    stats["documents_downloaded"] += 1

        db.commit()
        await notify_progress(total_invoices)  # Finished downloading

    # Phase 4: Parse all FDDQ PDFs in parallel to extract AWB numbers and amounts
    # Re-parse PDFs where AWB is missing OR amount is missing/zero (in case of earlier parsing issues)
    from sqlalchemy import or_
    fddqs_with_pdf = db.query(FddqInvoice).filter(
        FddqInvoice.pdf_path.isnot(None),
        or_(
            FddqInvoice.awb_number.is_(None),
            FddqInvoice.amount.is_(None),
            FddqInvoice.amount == 0
        )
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
                # Shipper/consignee from FDDQ PDF (used when no FRET invoice)
                if data.get("shipper_name"):
                    fddq.shipper_name = data["shipper_name"]
                if data.get("shipper_address"):
                    fddq.shipper_address = data["shipper_address"]
                if data.get("consignee_name"):
                    fddq.consignee_name = data["consignee_name"]
                if data.get("consignee_address"):
                    fddq.consignee_address = data["consignee_address"]
                logger.info(f"[PARSE] FDDQ {fddq.invoice_number}: AWB={data.get('awb_number')}, Montant={data.get('total_amount')}€, Exp={data.get('shipper_name')}")
                parsed_count += 1
            else:
                logger.warning(f"[PARSE] FDDQ {fddq.invoice_number}: Pas de données extraites")

        db.commit()
        logger.info(f"[PARSE] {parsed_count}/{len(fddqs_with_pdf)} FDDQ parsées avec succès")

    return stats
