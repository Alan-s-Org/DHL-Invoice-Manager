"""
Optimized parallel PDF parsing using multiprocessing.
Uses all CPU cores to speed up batch PDF parsing operations.
"""
import os
import logging
from concurrent.futures import ProcessPoolExecutor, as_completed
from typing import List, Dict, Tuple, Any, Optional
from functools import partial

# Get number of CPU cores (leave 1 free for system)
CPU_COUNT = max(1, (os.cpu_count() or 4) - 1)

logger = logging.getLogger("parallel-parser")


def _parse_fddq_worker(pdf_path: str) -> Dict[str, Any]:
    """Worker function for parsing a single FDDQ PDF (runs in separate process)."""
    # Import inside worker to avoid pickling issues
    from .pdf_parser import PdfParser
    try:
        return {"path": pdf_path, "data": PdfParser.parse_fddq(pdf_path), "error": None}
    except Exception as e:
        return {"path": pdf_path, "data": None, "error": str(e)}


def _parse_antelope_worker(pdf_path: str) -> Dict[str, Any]:
    """Worker function for parsing a single Antelope invoice PDF."""
    from .pdf_parser import PdfParser
    try:
        return {"path": pdf_path, "data": PdfParser.parse_antelope_invoice(pdf_path), "error": None}
    except Exception as e:
        return {"path": pdf_path, "data": None, "error": str(e)}


def _parse_ob_worker(pdf_path: str) -> Dict[str, Any]:
    """Worker function for parsing a single OB document PDF."""
    from .pdf_parser import PdfParser
    try:
        return {"path": pdf_path, "data": PdfParser.parse_ob_ib(pdf_path), "error": None}
    except Exception as e:
        return {"path": pdf_path, "data": None, "error": str(e)}


def parse_fddq_batch(
    pdf_paths: List[str],
    max_workers: Optional[int] = None,
    progress_callback: Optional[callable] = None
) -> Dict[str, Dict]:
    """
    Parse multiple FDDQ PDFs in parallel.

    Args:
        pdf_paths: List of PDF file paths to parse
        max_workers: Maximum number of parallel workers (default: CPU_COUNT)
        progress_callback: Optional callback(completed, total, current_file) for progress updates

    Returns:
        Dictionary mapping pdf_path -> parsed data
    """
    if not pdf_paths:
        return {}

    workers = max_workers or CPU_COUNT
    total = len(pdf_paths)
    logger.info(f"Parsing {total} FDDQ PDFs with {workers} workers")

    results = {}
    completed = 0

    # Use ProcessPoolExecutor for CPU-bound PDF parsing
    with ProcessPoolExecutor(max_workers=workers) as executor:
        futures = {executor.submit(_parse_fddq_worker, path): path for path in pdf_paths}

        for future in as_completed(futures):
            try:
                result = future.result()
                results[result["path"]] = result
                completed += 1
                if progress_callback:
                    progress_callback(completed, total, result["path"])
                logger.debug(f"[FDDQ] Parsed {completed}/{total}: {result['path']}")
            except Exception as e:
                path = futures[future]
                results[path] = {"path": path, "data": None, "error": str(e)}
                completed += 1
                if progress_callback:
                    progress_callback(completed, total, path)

    errors = sum(1 for r in results.values() if r["error"])
    logger.info(f"FDDQ parsing complete: {len(results) - errors} success, {errors} errors")

    return results


def parse_antelope_batch(
    pdf_paths: List[str],
    max_workers: Optional[int] = None,
    progress_callback: Optional[callable] = None
) -> Dict[str, Dict]:
    """
    Parse multiple Antelope invoice PDFs in parallel.

    Args:
        pdf_paths: List of PDF file paths to parse
        max_workers: Maximum number of parallel workers (default: CPU_COUNT)
        progress_callback: Optional callback(completed, total, current_file) for progress updates

    Returns:
        Dictionary mapping pdf_path -> parsed data
    """
    if not pdf_paths:
        return {}

    workers = max_workers or CPU_COUNT
    total = len(pdf_paths)
    logger.info(f"Parsing {total} Antelope PDFs with {workers} workers")

    results = {}
    completed = 0

    with ProcessPoolExecutor(max_workers=workers) as executor:
        futures = {executor.submit(_parse_antelope_worker, path): path for path in pdf_paths}

        for future in as_completed(futures):
            try:
                result = future.result()
                results[result["path"]] = result
                completed += 1
                if progress_callback:
                    progress_callback(completed, total, result["path"])
                logger.debug(f"[ANTELOPE] Parsed {completed}/{total}: {result['path']}")
            except Exception as e:
                path = futures[future]
                results[path] = {"path": path, "data": None, "error": str(e)}
                completed += 1
                if progress_callback:
                    progress_callback(completed, total, path)

    errors = sum(1 for r in results.values() if r["error"])
    logger.info(f"Antelope parsing complete: {len(results) - errors} success, {errors} errors")

    return results


def parse_ob_batch(
    pdf_paths: List[str],
    max_workers: Optional[int] = None,
    progress_callback: Optional[callable] = None
) -> Dict[str, Dict]:
    """
    Parse multiple OB document PDFs in parallel.

    Args:
        pdf_paths: List of PDF file paths to parse
        max_workers: Maximum number of parallel workers (default: CPU_COUNT)
        progress_callback: Optional callback(completed, total, current_file) for progress updates

    Returns:
        Dictionary mapping pdf_path -> parsed data
    """
    if not pdf_paths:
        return {}

    workers = max_workers or CPU_COUNT
    total = len(pdf_paths)
    logger.info(f"Parsing {total} OB PDFs with {workers} workers")

    results = {}
    completed = 0

    with ProcessPoolExecutor(max_workers=workers) as executor:
        futures = {executor.submit(_parse_ob_worker, path): path for path in pdf_paths}

        for future in as_completed(futures):
            try:
                result = future.result()
                results[result["path"]] = result
                completed += 1
                if progress_callback:
                    progress_callback(completed, total, result["path"])
                logger.debug(f"[OB] Parsed {completed}/{total}: {result['path']}")
            except Exception as e:
                path = futures[future]
                results[path] = {"path": path, "data": None, "error": str(e)}
                completed += 1
                if progress_callback:
                    progress_callback(completed, total, path)

    errors = sum(1 for r in results.values() if r["error"])
    logger.info(f"OB parsing complete: {len(results) - errors} success, {errors} errors")

    return results
