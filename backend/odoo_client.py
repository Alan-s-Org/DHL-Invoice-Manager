"""Odoo client for scraping invoices and documents using Playwright."""
import os
import re
import asyncio
import logging
from datetime import datetime
from pathlib import Path
from typing import Optional, Callable
from playwright.async_api import async_playwright, Page, Browser, TimeoutError as PlaywrightTimeout
from dotenv import load_dotenv

load_dotenv()

logger = logging.getLogger("odoo-client")

ODOO_URL = os.getenv("ODOO_URL", "https://dhl.antelopesbh.fr")
ODOO_USER = os.getenv("ODOO_USER", "")
ODOO_PASSWORD = os.getenv("ODOO_PASSWORD", "")
PDF_STORAGE_PATH = Path(os.getenv("PDF_STORAGE_PATH", "./data/pdfs"))

# Timeouts (in milliseconds)
DEFAULT_TIMEOUT = 30000  # 30 seconds for normal operations
PAGE_LOAD_TIMEOUT = 60000  # 60 seconds for page loads
NETWORK_IDLE_TIMEOUT = 30000  # 30 seconds for network idle

# Retry settings
MAX_RETRIES = 3
RETRY_DELAY = 2  # seconds


class OdooClient:
    """Client to scrape Odoo portal for invoices and PDFs."""

    def __init__(self, username: str = None, password: str = None):
        """
        Initialize OdooClient.

        Args:
            username: Odoo username (email). If not provided, uses ODOO_USER env var.
            password: Odoo password. If not provided, uses ODOO_PASSWORD env var.
        """
        self.browser: Optional[Browser] = None
        self.page: Optional[Page] = None
        self.playwright = None
        self.logged_in = False
        self._cancel_check: Optional[Callable[[], None]] = None
        # Use provided credentials or fall back to env vars
        self._username = username or ODOO_USER
        self._password = password or ODOO_PASSWORD
        PDF_STORAGE_PATH.mkdir(parents=True, exist_ok=True)

        # Pool of additional pages for concurrent operations
        self._page_pool: list[Page] = []
        self._page_pool_lock = asyncio.Lock()
        self._max_concurrent_pages = 5  # Number of concurrent pages for detail fetching

        if not self._username or not self._password:
            raise ValueError("Odoo credentials required: provide username/password or set ODOO_USER/ODOO_PASSWORD env vars")

    def set_cancel_check(self, cancel_check: Callable[[], None]):
        """Set a callback to check for cancellation. Should raise if cancelled."""
        self._cancel_check = cancel_check

    def _check_cancel(self):
        """Check if cancellation was requested."""
        if self._cancel_check:
            self._cancel_check()

    async def __aenter__(self):
        await self.connect()
        return self

    async def __aexit__(self, exc_type, exc_val, exc_tb):
        await self.disconnect()

    async def connect(self):
        """Initialize browser and login to Odoo."""
        logger.info("[ODOO] Initializing browser...")
        self.playwright = await async_playwright().start()
        self.browser = await self.playwright.chromium.launch(headless=True)
        self.page = await self.browser.new_page()
        self.page.set_default_timeout(DEFAULT_TIMEOUT)
        await self.login()
        logger.info("[ODOO] Connected and logged in successfully")

    async def disconnect(self):
        """Close browser connection."""
        logger.info("[ODOO] Disconnecting...")
        # Close pooled pages first
        for page in self._page_pool:
            try:
                await page.close()
            except Exception as e:
                logger.warning(f"[ODOO] Error closing pooled page: {e}")
        self._page_pool = []

        if self.browser:
            try:
                await self.browser.close()
            except Exception as e:
                logger.warning(f"[ODOO] Error closing browser: {e}")
        if self.playwright:
            try:
                await self.playwright.stop()
            except Exception as e:
                logger.warning(f"[ODOO] Error stopping playwright: {e}")
        self.browser = None
        self.page = None
        self.playwright = None
        self.logged_in = False

    def is_connected(self) -> bool:
        """Check if browser connection is healthy."""
        return self.browser is not None and self.page is not None and self.logged_in

    async def ensure_connected(self):
        """Ensure browser is connected, reconnect if needed."""
        if not self.is_connected():
            logger.warning("[ODOO] Connection lost, reconnecting...")
            await self.disconnect()
            await self.connect()

    async def _create_authenticated_page(self) -> Page:
        """Create a new page that shares the browser context (cookies/session)."""
        if not self.browser:
            raise RuntimeError("Browser not initialized")
        new_page = await self.browser.new_page()
        new_page.set_default_timeout(DEFAULT_TIMEOUT)
        return new_page

    async def _get_page_from_pool(self) -> Page:
        """Get a page from the pool or create a new one."""
        async with self._page_pool_lock:
            if self._page_pool:
                return self._page_pool.pop()
            return await self._create_authenticated_page()

    async def _return_page_to_pool(self, page: Page):
        """Return a page to the pool for reuse."""
        async with self._page_pool_lock:
            if len(self._page_pool) < self._max_concurrent_pages:
                self._page_pool.append(page)
            else:
                await page.close()

    async def get_invoice_details_concurrent(
        self,
        odoo_ids: list[int],
        progress_callback=None
    ) -> dict[int, dict]:
        """
        Fetch invoice details for multiple invoices CONCURRENTLY using multiple pages.
        This is MUCH faster than fetching one by one.

        Args:
            odoo_ids: List of Odoo invoice IDs to fetch
            progress_callback: Optional async callback(completed, total) for progress updates

        Returns:
            Dict mapping odoo_id -> details dict
        """
        if not odoo_ids:
            return {}

        results = {}
        total = len(odoo_ids)
        completed = 0
        semaphore = asyncio.Semaphore(self._max_concurrent_pages)

        async def fetch_one(odoo_id: int) -> tuple[int, dict]:
            nonlocal completed
            self._check_cancel()
            page = await self._get_page_from_pool()
            try:
                details = await self._get_invoice_details_with_page(page, odoo_id)
                completed += 1
                if progress_callback:
                    await progress_callback(completed, total)
                return odoo_id, details
            finally:
                await self._return_page_to_pool(page)

        async def fetch_with_semaphore(odoo_id: int) -> tuple[int, dict]:
            async with semaphore:
                return await fetch_one(odoo_id)

        tasks = [fetch_with_semaphore(oid) for oid in odoo_ids]
        task_results = await asyncio.gather(*tasks, return_exceptions=True)

        for result in task_results:
            if isinstance(result, Exception):
                if isinstance(result, asyncio.CancelledError):
                    raise result
                logger.error(f"[ODOO] Detail fetch error: {result}")
                continue
            odoo_id, details = result
            results[odoo_id] = details

        return results

    async def _get_invoice_details_with_page(self, page: Page, odoo_id: int) -> dict:
        """Get invoice details using a specific page (for concurrent fetching)."""
        self._check_cancel()

        url = f"{ODOO_URL}/my/invoices/{odoo_id}"

        # Navigate with retry logic
        for attempt in range(MAX_RETRIES):
            self._check_cancel()
            try:
                await page.goto(url, timeout=PAGE_LOAD_TIMEOUT)
                await page.wait_for_load_state("networkidle", timeout=NETWORK_IDLE_TIMEOUT)
                break
            except PlaywrightTimeout:
                logger.warning(f"[ODOO] Timeout loading invoice {odoo_id} (attempt {attempt + 1}/{MAX_RETRIES})")
                if attempt < MAX_RETRIES - 1:
                    await asyncio.sleep(RETRY_DELAY * (attempt + 1))
            except Exception as e:
                logger.error(f"[ODOO] Error loading invoice {odoo_id}: {e}")
                if attempt == MAX_RETRIES - 1:
                    return {"odoo_id": odoo_id, "error": str(e)}
                await asyncio.sleep(RETRY_DELAY * (attempt + 1))
        else:
            return {"odoo_id": odoo_id, "error": "Failed to load page after retries"}

        # Parse details (same logic as get_invoice_details but using provided page)
        details = {
            "odoo_id": odoo_id,
            "documents": [],
            "line_items": [],
            "status": None,
            "amount_total": None,
            "amount_untaxed": None,
            "amount_tax": None,
            "currency": "EUR",
            "partner_name": None,
            "payment_state": None,
            "access_token": None,
        }

        # Extract access_token
        current_url = page.url
        token_match = re.search(r"access_token=([a-f0-9-]+)", current_url)
        if token_match:
            details["access_token"] = token_match.group(1)
        else:
            try:
                page_content = await page.content()
                token_patterns = [
                    r'access_token=([a-f0-9-]{36})',
                    r'"access_token":\s*"([a-f0-9-]{36})"',
                    r"'access_token':\s*'([a-f0-9-]{36})'",
                ]
                for pattern in token_patterns:
                    match = re.search(pattern, page_content)
                    if match:
                        details["access_token"] = match.group(1)
                        break
            except Exception as e:
                logger.warning(f"[ODOO] Could not extract access_token: {e}")

        # Get page text for pattern matching
        page_text = await page.inner_text("body")

        header = await page.query_selector(".card-header, .o_portal_sidebar, #portal_sidebar")
        if header:
            header_text = await header.inner_text()
            page_text = header_text + "\n" + page_text

        # Extract sequence number (FRET)
        seq_match = re.search(r"(SBHIR\d+)", page_text)
        if seq_match:
            details["sequence_number"] = seq_match.group(1)

        # Extract AWB (FDDQ)
        awb_match = re.search(r"AWB[:\s]*(\d{10})", page_text, re.IGNORECASE)
        if awb_match:
            details["awb_number"] = awb_match.group(1)

        # DDQ reference
        ddq_match = re.search(r"(DDQ\d+-\d+)", page_text)
        if ddq_match:
            details["ddq_reference"] = ddq_match.group(1)

        # Payment status
        status_selectors = [
            ".o_portal_sidebar .badge",
            "#portal_sidebar .badge",
            ".card-header .badge",
            "span.badge",
            ".o_payment_state",
        ]
        for selector in status_selectors:
            status_elem = await page.query_selector(selector)
            if status_elem:
                status_text = await status_elem.inner_text()
                details["payment_state"] = status_text.strip()
                details["status"] = self._parse_status(status_text)
                break

        # Amounts
        total_patterns = [
            (r"Total\s*[:\s]*([€\d\s,\.]+)", "amount_total"),
            (r"Montant\s+Total\s*[:\s]*([€\d\s,\.]+)", "amount_total"),
            (r"Total\s+TTC\s*[:\s]*([€\d\s,\.]+)", "amount_total"),
            (r"Total\s+HT\s*[:\s]*([€\d\s,\.]+)", "amount_untaxed"),
            (r"Sous-?total\s*[:\s]*([€\d\s,\.]+)", "amount_untaxed"),
            (r"TVA\s*[:\s]*([€\d\s,\.]+)", "amount_tax"),
            (r"Taxes?\s*[:\s]*([€\d\s,\.]+)", "amount_tax"),
        ]
        for pattern, field in total_patterns:
            match = re.search(pattern, page_text, re.IGNORECASE)
            if match and details[field] is None:
                amount = self._parse_amount(match.group(1))
                if amount is not None:
                    details[field] = amount

        # Partner name
        partner_patterns = [
            r"Client\s*[:\s]*([^\n]+)",
            r"Facturé\s+à\s*[:\s]*([^\n]+)",
            r"Destinataire\s*[:\s]*([^\n]+)",
        ]
        for pattern in partner_patterns:
            match = re.search(pattern, page_text, re.IGNORECASE)
            if match:
                details["partner_name"] = match.group(1).strip()
                break

        # Documents
        doc_selectors = [
            'a[href*="/web/content/"]',
            'a[href*="/documents/"]',
            'a.o_download',
            'a[download]',
            '.o_portal_chatter_attachment a',
            '.o_attachment a',
        ]
        doc_links = []
        for selector in doc_selectors:
            links = await page.query_selector_all(selector)
            if links:
                doc_links.extend(links)

        seen_hrefs = set()
        unique_links = []
        for link in doc_links:
            href = await link.get_attribute("href")
            if href and href not in seen_hrefs:
                seen_hrefs.add(href)
                unique_links.append(link)

        for link in unique_links:
            doc_name = await link.inner_text()
            doc_href = await link.get_attribute("href")
            if doc_name and doc_href:
                doc_name_clean = doc_name.strip()
                doc_name_lower = doc_name_clean.lower()

                if "OB_" in doc_name_clean or "OB " in doc_name_clean:
                    doc_type = "OB"
                elif "IB_" in doc_name_clean or "IB " in doc_name_clean:
                    doc_type = "IB"
                elif "declaration" in doc_name_lower:
                    doc_type = "Declaration DDQ"
                elif "invoice" in doc_name_lower:
                    doc_type = "Facture"
                elif "awb" in doc_name_lower:
                    doc_type = "AWB"
                else:
                    doc_type = "Autre"

                details["documents"].append({
                    "name": doc_name_clean,
                    "url": doc_href,
                    "type": doc_type
                })

        return details

    async def _safe_goto(self, url: str, retries: int = MAX_RETRIES) -> bool:
        """Navigate to URL with retry logic and timeout."""
        for attempt in range(retries):
            self._check_cancel()
            try:
                await self.page.goto(url, timeout=PAGE_LOAD_TIMEOUT)
                await self.page.wait_for_load_state("networkidle", timeout=NETWORK_IDLE_TIMEOUT)
                return True
            except PlaywrightTimeout:
                logger.warning(f"[ODOO] Timeout loading {url} (attempt {attempt + 1}/{retries})")
                if attempt < retries - 1:
                    await asyncio.sleep(RETRY_DELAY * (attempt + 1))
                    await self.ensure_connected()
            except Exception as e:
                logger.error(f"[ODOO] Error loading {url}: {e} (attempt {attempt + 1}/{retries})")
                if attempt < retries - 1:
                    await asyncio.sleep(RETRY_DELAY * (attempt + 1))
                    await self.ensure_connected()
        return False

    async def login(self):
        """Login to Odoo portal."""
        if not self.page:
            raise RuntimeError("Browser not initialized")

        logger.info(f"[ODOO] Logging in as {self._username}...")
        for attempt in range(MAX_RETRIES):
            try:
                await self.page.goto(f"{ODOO_URL}/web/login", timeout=PAGE_LOAD_TIMEOUT)
                await self.page.fill('input[name="login"]', self._username)
                await self.page.fill('input[name="password"]', self._password)
                await self.page.click('button[type="submit"]')
                await self.page.wait_for_load_state("networkidle", timeout=NETWORK_IDLE_TIMEOUT)
                self.logged_in = True
                return
            except PlaywrightTimeout:
                logger.warning(f"[ODOO] Login timeout (attempt {attempt + 1}/{MAX_RETRIES})")
                if attempt < MAX_RETRIES - 1:
                    await asyncio.sleep(RETRY_DELAY * (attempt + 1))
            except Exception as e:
                logger.error(f"[ODOO] Login error: {e} (attempt {attempt + 1}/{MAX_RETRIES})")
                if attempt < MAX_RETRIES - 1:
                    await asyncio.sleep(RETRY_DELAY * (attempt + 1))

        raise RuntimeError("Failed to login to Odoo after multiple attempts")

    async def get_invoices_list(
        self,
        invoice_type: str = "all",
        max_pages: int = None,
        quick_mode: bool = False,
        existing_check: callable = None
    ) -> list[dict]:
        """
        Scrape list of invoices from Odoo portal.

        Args:
            invoice_type: 'fret', 'fddq', or 'all'
            max_pages: Maximum number of pages to fetch (None = no limit, up to 50)
            quick_mode: If True, only fetch first page (fastest option)
            existing_check: Optional callback(invoice_number) -> bool that returns True
                           if invoice already exists. When provided, stops fetching
                           when a page has ALL invoices already existing (caught up).

        Returns:
            List of invoice dictionaries with basic info
        """
        import time
        start_time = time.time()

        # Quick mode = only first page
        if quick_mode:
            max_pages = 1

        mode_str = f"quick({max_pages} page)" if quick_mode else (f"limited({max_pages} pages)" if max_pages else "full")
        logger.info(f"[ODOO] ====== START get_invoices_list('{invoice_type}', mode={mode_str}) ======")

        if not self.page or not self.logged_in:
            logger.info(f"[ODOO] Not connected, reconnecting...")
            await self.ensure_connected()
            logger.info(f"[ODOO] Reconnected in {time.time() - start_time:.2f}s")

        invoices = []
        consecutive_empty_pages = 0
        max_empty_pages = 2  # Stop after 2 consecutive empty pages

        # Navigate to portal invoices page - get pages based on mode
        page_num = 1
        page_limit = max_pages if max_pages else 50  # Default safety limit

        while page_num <= page_limit:
            self._check_cancel()  # Check for cancellation on each page
            page_start = time.time()

            url = f"{ODOO_URL}/my/invoices?page={page_num}"
            logger.info(f"[ODOO] Loading {invoice_type.upper()} list page {page_num}/{page_limit}...")

            if not await self._safe_goto(url):
                logger.error(f"[ODOO] Failed to load page {page_num} after retries")
                break

            logger.info(f"[ODOO] Page {page_num} loaded in {time.time() - page_start:.2f}s")

            # Get all invoice rows
            try:
                invoice_elements = await self.page.query_selector_all("table tbody tr")
                logger.info(f"[ODOO] Page {page_num}: found {len(invoice_elements)} table rows")
            except Exception as e:
                logger.error(f"[ODOO] Error querying invoice table: {e}")
                break

            if not invoice_elements:
                logger.info(f"[ODOO] Page {page_num}: no invoice rows, consecutive_empty={consecutive_empty_pages + 1}")
                consecutive_empty_pages += 1
                if consecutive_empty_pages >= max_empty_pages:
                    logger.info(f"[ODOO] Stopping: {max_empty_pages} consecutive empty pages")
                    break
                page_num += 1
                continue

            consecutive_empty_pages = 0
            page_invoices = []
            for row in invoice_elements:
                try:
                    invoice_data = await self._parse_invoice_row(row, invoice_type)
                    if invoice_data:
                        page_invoices.append(invoice_data)
                except Exception as e:
                    logger.warning(f"[ODOO] Error parsing invoice row: {e}")
                    continue

            if not page_invoices:
                # No matching invoices on this page, but might be more on next
                logger.info(f"[ODOO] Page {page_num}: no {invoice_type.upper()} invoices matched, consecutive_empty={consecutive_empty_pages + 1}")
                consecutive_empty_pages += 1
                if consecutive_empty_pages >= max_empty_pages:
                    logger.info(f"[ODOO] Stopping: {max_empty_pages} consecutive pages without matching invoices")
                    break
            else:
                consecutive_empty_pages = 0

                # Incremental mode: check how many already exist
                if existing_check:
                    new_invoices = []
                    existing_count = 0
                    for inv in page_invoices:
                        if existing_check(inv["invoice_number"]):
                            existing_count += 1
                        else:
                            new_invoices.append(inv)

                    # Add only new invoices
                    invoices.extend(new_invoices)
                    logger.info(f"[ODOO] Page {page_num}: {len(new_invoices)} new, {existing_count} existing {invoice_type.upper()} invoices (total new: {len(invoices)})")

                    # If ALL invoices on this page already exist, we've caught up
                    if existing_count == len(page_invoices) and page_num > 1:
                        logger.info(f"[ODOO] Incremental mode: all {existing_count} invoices on page {page_num} already exist - caught up!")
                        break
                else:
                    invoices.extend(page_invoices)
                    logger.info(f"[ODOO] Page {page_num}: added {len(page_invoices)} {invoice_type.upper()} invoices (total: {len(invoices)})")

            page_num += 1

        elapsed = time.time() - start_time
        logger.info(f"[ODOO] ====== END get_invoices_list('{invoice_type}') ======")
        logger.info(f"[ODOO] Found {len(invoices)} {invoice_type} invoices across {page_num - 1} pages in {elapsed:.2f}s")
        return invoices

    async def _parse_invoice_row(self, row, invoice_type: str) -> Optional[dict]:
        """Parse a single invoice row from the table."""
        cells = await row.query_selector_all("td")
        if len(cells) < 3:
            return None

        invoice_link = await row.query_selector("a")
        if not invoice_link:
            return None

        invoice_number = await invoice_link.inner_text()
        invoice_number = invoice_number.strip()

        # Filter by type if specified (DHL and RDHL are both FRET invoices)
        if invoice_type == "fret" and not (invoice_number.startswith("DHL") or invoice_number.startswith("RDHL")):
            return None
        if invoice_type == "fddq" and not invoice_number.startswith("FDDQ"):
            return None

        # Get invoice URL, ID, and access_token
        href = await invoice_link.get_attribute("href")
        odoo_id = None
        access_token = None
        if href:
            match = re.search(r"/my/invoices/(\d+)", href)
            if match:
                odoo_id = int(match.group(1))
            # Extract access_token from URL
            token_match = re.search(r"access_token=([a-f0-9-]+)", href)
            if token_match:
                access_token = token_match.group(1)

        # Extract cells - Odoo portal typically has:
        # Invoice Number | Invoice Date | Due Date | Amount | Status
        # Or sometimes: Invoice Number | Date | Amount | Status
        cell_texts = []
        for cell in cells:
            text = await cell.inner_text()
            cell_texts.append(text.strip())

        # Try to determine column layout
        invoice_date = None
        due_date = None
        amount = None
        status = "unpaid"

        # Look for status badge in row
        status_badge = await row.query_selector(".badge, .label, .o_payment_state, span.text-muted, span.text-success, span.text-danger, span.text-warning")
        if status_badge:
            status_text = await status_badge.inner_text()
            status = self._parse_status(status_text)

        # Parse cells based on content
        for i, text in enumerate(cell_texts):
            # Skip first cell (invoice number)
            if i == 0:
                continue

            # Try to parse as date
            parsed_date = self._parse_date(text)
            if parsed_date:
                if not invoice_date:
                    invoice_date = parsed_date
                elif not due_date:
                    due_date = parsed_date
                continue

            # Try to parse as amount
            if "€" in text or "EUR" in text or re.match(r"[\d\s,\.]+", text):
                parsed_amount = self._parse_amount(text)
                if parsed_amount is not None and parsed_amount > 0:
                    amount = parsed_amount
                    continue

            # Check for status keywords
            if any(kw in text.lower() for kw in ["payé", "paid", "impayé", "unpaid", "retard", "overdue", "attente", "pending", "en cours"]):
                status = self._parse_status(text)

        return {
            "invoice_number": invoice_number,
            "odoo_id": odoo_id,
            "access_token": access_token,
            "invoice_date": invoice_date,
            "due_date": due_date,
            "amount": amount,
            "status": status,
            "url": href
        }

    async def get_invoice_details(self, odoo_id: int) -> dict:
        """
        Get detailed information about a specific invoice.

        Args:
            odoo_id: Odoo invoice ID

        Returns:
            Invoice details dictionary
        """
        if not self.page or not self.logged_in:
            await self.ensure_connected()

        self._check_cancel()

        url = f"{ODOO_URL}/my/invoices/{odoo_id}"
        if not await self._safe_goto(url):
            logger.error(f"[ODOO] Failed to load invoice details for {odoo_id}")
            return {"odoo_id": odoo_id, "error": "Failed to load page"}

        details = {
            "odoo_id": odoo_id,
            "documents": [],
            "line_items": [],
            "status": None,
            "amount_total": None,
            "amount_untaxed": None,
            "amount_tax": None,
            "currency": "EUR",
            "partner_name": None,
            "payment_state": None,
            "access_token": None,
        }

        # Try to extract access_token from URL or page content
        current_url = self.page.url
        token_match = re.search(r"access_token=([a-f0-9-]+)", current_url)
        if token_match:
            details["access_token"] = token_match.group(1)
        else:
            # Try to find access_token in page content (share links, forms, etc.)
            try:
                page_content = await self.page.content()
                # Look for access_token in links or hidden fields
                token_patterns = [
                    r'access_token=([a-f0-9-]{36})',  # UUID format
                    r'"access_token":\s*"([a-f0-9-]{36})"',  # JSON format
                    r"'access_token':\s*'([a-f0-9-]{36})'",  # JSON with single quotes
                ]
                for pattern in token_patterns:
                    match = re.search(pattern, page_content)
                    if match:
                        details["access_token"] = match.group(1)
                        break
            except Exception as e:
                logger.warning(f"[ODOO] Could not extract access_token: {e}")

        # Get full page text for pattern matching
        page_text = await self.page.inner_text("body")

        # Extract invoice header info
        header = await self.page.query_selector(".card-header, .o_portal_sidebar, #portal_sidebar")
        if header:
            header_text = await header.inner_text()
            page_text = header_text + "\n" + page_text

        # Try to extract sequence number (for FRET invoices)
        seq_match = re.search(r"(SBHIR\d+)", page_text)
        if seq_match:
            details["sequence_number"] = seq_match.group(1)

        # Try to extract AWB (for FDDQ invoices)
        awb_match = re.search(r"AWB[:\s]*(\d{10})", page_text, re.IGNORECASE)
        if awb_match:
            details["awb_number"] = awb_match.group(1)

        # Try to extract DDQ reference
        ddq_match = re.search(r"(DDQ\d+-\d+)", page_text)
        if ddq_match:
            details["ddq_reference"] = ddq_match.group(1)

        # Extract payment status from various possible elements
        status_selectors = [
            ".o_portal_sidebar .badge",
            "#portal_sidebar .badge",
            ".card-header .badge",
            "span.badge",
            ".o_payment_state",
        ]
        for selector in status_selectors:
            status_elem = await self.page.query_selector(selector)
            if status_elem:
                status_text = await status_elem.inner_text()
                details["payment_state"] = status_text.strip()
                details["status"] = self._parse_status(status_text)
                break

        # Extract amounts from the page
        # Look for Total, Subtotal, Tax patterns
        total_patterns = [
            (r"Total\s*[:\s]*([€\d\s,\.]+)", "amount_total"),
            (r"Montant\s+Total\s*[:\s]*([€\d\s,\.]+)", "amount_total"),
            (r"Total\s+TTC\s*[:\s]*([€\d\s,\.]+)", "amount_total"),
            (r"Total\s+HT\s*[:\s]*([€\d\s,\.]+)", "amount_untaxed"),
            (r"Sous-?total\s*[:\s]*([€\d\s,\.]+)", "amount_untaxed"),
            (r"TVA\s*[:\s]*([€\d\s,\.]+)", "amount_tax"),
            (r"Taxes?\s*[:\s]*([€\d\s,\.]+)", "amount_tax"),
        ]

        for pattern, field in total_patterns:
            match = re.search(pattern, page_text, re.IGNORECASE)
            if match and details[field] is None:
                amount = self._parse_amount(match.group(1))
                if amount is not None:
                    details[field] = amount

        # Extract partner/customer name
        partner_patterns = [
            r"Client\s*[:\s]*([^\n]+)",
            r"Facturé\s+à\s*[:\s]*([^\n]+)",
            r"Destinataire\s*[:\s]*([^\n]+)",
        ]
        for pattern in partner_patterns:
            match = re.search(pattern, page_text, re.IGNORECASE)
            if match:
                details["partner_name"] = match.group(1).strip()
                break

        # Extract line items from table
        line_items_table = await self.page.query_selector("table.table tbody, #portal_sale_content table tbody")
        if line_items_table:
            rows = await line_items_table.query_selector_all("tr")
            for row in rows:
                cells = await row.query_selector_all("td")
                if len(cells) >= 2:
                    item = {}
                    texts = []
                    for cell in cells:
                        text = await cell.inner_text()
                        texts.append(text.strip())

                    if texts:
                        item["description"] = texts[0]
                        for t in texts[1:]:
                            amt = self._parse_amount(t)
                            if amt is not None:
                                if "quantity" not in item and amt == int(amt):
                                    item["quantity"] = int(amt)
                                elif "unit_price" not in item:
                                    item["unit_price"] = amt
                                else:
                                    item["subtotal"] = amt

                        if item.get("description"):
                            details["line_items"].append(item)

        # Extract attached documents - try multiple selectors
        doc_selectors = [
            'a[href*="/web/content/"]',
            'a[href*="/documents/"]',
            'a.o_download',
            'a[download]',
            '.o_portal_chatter_attachment a',
            '.o_attachment a',
        ]
        doc_links = []
        for selector in doc_selectors:
            links = await self.page.query_selector_all(selector)
            if links:
                logger.info(f"[ODOO] Found {len(links)} document links with selector: {selector}")
                doc_links.extend(links)

        # Remove duplicates based on href
        seen_hrefs = set()
        unique_links = []
        for link in doc_links:
            href = await link.get_attribute("href")
            if href and href not in seen_hrefs:
                seen_hrefs.add(href)
                unique_links.append(link)
        doc_links = unique_links
        logger.info(f"[ODOO] Total unique document links found: {len(doc_links)}")

        for link in doc_links:
            doc_name = await link.inner_text()
            doc_href = await link.get_attribute("href")
            logger.info(f"[ODOO] Document link: name='{doc_name}', href='{doc_href}'")
            if doc_name and doc_href:
                doc_name_clean = doc_name.strip()
                doc_name_lower = doc_name_clean.lower()

                # Determine document type
                if "OB_" in doc_name_clean or "OB " in doc_name_clean:
                    doc_type = "OB"
                elif "IB_" in doc_name_clean or "IB " in doc_name_clean:
                    doc_type = "IB"
                elif "declaration" in doc_name_lower:
                    doc_type = "Declaration DDQ"
                elif "invoice" in doc_name_lower:
                    doc_type = "Facture"  # Matches _invoice, _invoices, invoice.pdf, etc.
                elif "awb" in doc_name_lower:
                    doc_type = "AWB"
                else:
                    doc_type = "Autre"

                details["documents"].append({
                    "name": doc_name_clean,
                    "url": doc_href,
                    "type": doc_type
                })

        # Extract payment link (Payzen or other payment providers)
        payment_link = await self._extract_payment_link()
        if payment_link:
            details["payment_link"] = payment_link

        return details

    async def get_payment_url(self, odoo_id: int, access_token: str = None) -> Optional[str]:
        """
        Get the Odoo invoice payment page URL.

        Returns the direct Odoo invoice URL where the user can click "Payer" manually.
        PayZen automatic extraction was removed because Odoo's payment flow requires
        specific JavaScript context that cannot be replicated via scraping.

        Args:
            odoo_id: Odoo invoice ID
            access_token: Optional access token for portal access

        Returns:
            Odoo invoice URL for payment
        """
        # Build URL with access token if provided
        url = f"{ODOO_URL}/my/invoices/{odoo_id}"
        if access_token:
            url += f"?access_token={access_token}"

        logger.info(f"[ODOO] Returning Odoo invoice URL for payment: {url}")
        return url

    async def _extract_payment_link(self) -> Optional[str]:
        """Extract payment link from invoice page (Payzen, etc.)."""
        if not self.page:
            return None

        current_url = self.page.url

        # First try: Look for direct payment links in page content
        try:
            page_content = await self.page.content()
            # Look for Payzen URLs directly in the page
            payzen_match = re.search(r'https?://[^"\s\']*payzen[^"\s\']*', page_content)
            if payzen_match:
                return payzen_match.group(0).rstrip('"\'')
        except:
            pass

        # Second try: Click through the "Pay Now" button to get the payment URL
        try:
            # Look for "Payer maintenant" or similar payment button
            pay_button_selectors = [
                'a:has-text("Payer maintenant")',
                'button:has-text("Payer maintenant")',
                'a:has-text("Pay Now")',
                'a.btn-primary:has-text("Payer")',
                'button.btn-primary:has-text("Payer")',
                'a[href*="/payment/"]',
                'a[href*="/pay"]',
            ]

            for selector in pay_button_selectors:
                try:
                    elem = await self.page.query_selector(selector)
                    if elem:
                        href = await elem.get_attribute("href")
                        if href:
                            # If it's a direct payment URL, follow it
                            full_url = href if href.startswith("http") else f"{ODOO_URL}{href}"

                            # Navigate to the payment page to get the actual PayZen link
                            await self.page.goto(full_url)
                            await self.page.wait_for_load_state("networkidle")

                            # Check if we got redirected to PayZen
                            if "payzen" in self.page.url.lower():
                                payment_url = self.page.url
                                # Navigate back to original page
                                await self.page.goto(current_url)
                                await self.page.wait_for_load_state("networkidle")
                                return payment_url

                            # Look for PayZen link on this payment page
                            payment_content = await self.page.content()
                            payzen_match = re.search(r'https?://[^"\s\']*payzen[^"\s\']*', payment_content)
                            if payzen_match:
                                payment_url = payzen_match.group(0).rstrip('"\'')
                                await self.page.goto(current_url)
                                await self.page.wait_for_load_state("networkidle")
                                return payment_url

                            # Try clicking the final "Payer" button on the payment modal/page
                            final_pay_selectors = [
                                'a:has-text("Payer"):not(:has-text("maintenant"))',
                                'button:has-text("Payer"):not(:has-text("maintenant"))',
                                'input[type="submit"][value*="Payer"]',
                                'form[action*="payzen"] button[type="submit"]',
                            ]

                            for final_selector in final_pay_selectors:
                                try:
                                    final_btn = await self.page.query_selector(final_selector)
                                    if final_btn:
                                        # Click and wait for navigation
                                        async with self.page.expect_navigation(timeout=5000):
                                            await final_btn.click()

                                        # Check if we're now on PayZen
                                        if "payzen" in self.page.url.lower():
                                            payment_url = self.page.url
                                            await self.page.goto(current_url)
                                            await self.page.wait_for_load_state("networkidle")
                                            return payment_url
                                except:
                                    continue

                            # Return to original page
                            await self.page.goto(current_url)
                            await self.page.wait_for_load_state("networkidle")

                            # If we couldn't get PayZen URL, return the payment page URL
                            return full_url
                except Exception as e:
                    print(f"Payment extraction attempt failed: {e}")
                    continue
        except Exception as e:
            print(f"Payment link extraction error: {e}")

        # Fallback: Return the invoice page URL with /pay suffix as a hint
        # This allows users to manually complete the payment
        invoice_id_match = re.search(r'/my/invoices/(\d+)', current_url)
        if invoice_id_match:
            return f"{ODOO_URL}/my/invoices/{invoice_id_match.group(1)}"

        return None

    async def download_pdf(self, url: str, filename: str, subfolder: str = "") -> str:
        """
        Download a PDF file from Odoo.

        Args:
            url: URL to download from
            filename: Target filename
            subfolder: Optional subfolder within PDF storage

        Returns:
            Local path to downloaded file
        """
        self._check_cancel()

        if not self.page or not self.logged_in:
            await self.ensure_connected()

        target_dir = PDF_STORAGE_PATH / subfolder if subfolder else PDF_STORAGE_PATH
        target_dir.mkdir(parents=True, exist_ok=True)
        target_path = target_dir / filename

        full_url = url if url.startswith("http") else f"{ODOO_URL}{url}"

        # Retry logic for downloads
        for attempt in range(MAX_RETRIES):
            self._check_cancel()
            try:
                # Use the page's request context to download with session cookies
                response = await self.page.request.get(full_url, timeout=PAGE_LOAD_TIMEOUT)

                if response.ok:
                    content = await response.body()
                    with open(target_path, 'wb') as f:
                        f.write(content)
                    return str(target_path)
                else:
                    logger.warning(f"[ODOO] Download failed HTTP {response.status} for {filename} (attempt {attempt + 1}/{MAX_RETRIES})")
            except PlaywrightTimeout:
                logger.warning(f"[ODOO] Download timeout for {filename} (attempt {attempt + 1}/{MAX_RETRIES})")
            except Exception as e:
                logger.warning(f"[ODOO] Download error for {filename}: {e} (attempt {attempt + 1}/{MAX_RETRIES})")

            if attempt < MAX_RETRIES - 1:
                await asyncio.sleep(RETRY_DELAY * (attempt + 1))
                await self.ensure_connected()

        raise Exception(f"Failed to download {filename} after {MAX_RETRIES} attempts")

    async def download_invoice_pdf(self, odoo_id: int, invoice_number: str) -> str:
        """
        Download the main PDF for an invoice.

        Args:
            odoo_id: Odoo invoice ID
            invoice_number: Invoice number for filename

        Returns:
            Local path to downloaded file
        """
        url = f"{ODOO_URL}/my/invoices/{odoo_id}?report_type=pdf&download=true"
        filename = f"{invoice_number.replace('/', '-')}.pdf"
        subfolder = "fret" if invoice_number.startswith("DHL") else "fddq"
        return await self.download_pdf(url, filename, subfolder)

    def _parse_date(self, date_str: str) -> Optional[datetime]:
        """Parse date string to datetime."""
        date_str = date_str.strip()
        for fmt in ["%d/%m/%Y", "%Y-%m-%d", "%d-%m-%Y", "%d %b %Y", "%d %B %Y"]:
            try:
                return datetime.strptime(date_str, fmt)
            except ValueError:
                continue
        return None

    def _parse_amount(self, amount_str: str) -> Optional[float]:
        """Parse amount string to float."""
        try:
            # Remove currency symbols and spaces
            cleaned = re.sub(r"[€$EUR\s]", "", amount_str, flags=re.IGNORECASE)
            # Handle European format (space as thousands, comma as decimal)
            # First, remove spaces used as thousands separator
            cleaned = cleaned.replace(" ", "")
            # If there's both comma and dot, determine which is decimal
            if "," in cleaned and "." in cleaned:
                # European: 1.234,56 -> 1234.56
                if cleaned.rfind(",") > cleaned.rfind("."):
                    cleaned = cleaned.replace(".", "").replace(",", ".")
                # US: 1,234.56 -> 1234.56
                else:
                    cleaned = cleaned.replace(",", "")
            elif "," in cleaned:
                # Could be European decimal or thousands
                # If after comma there are exactly 2 digits at end, it's decimal
                if re.search(r",\d{2}$", cleaned):
                    cleaned = cleaned.replace(",", ".")
                else:
                    cleaned = cleaned.replace(",", "")

            # Extract the number
            numbers = re.findall(r"-?[\d.]+", cleaned)
            if numbers:
                return float(numbers[-1])
        except (ValueError, IndexError):
            pass
        return None

    def _parse_status(self, status_str: str) -> str:
        """Parse status string to normalized status."""
        status_str = status_str.strip().lower()

        # Paid statuses
        if any(kw in status_str for kw in ["payé", "paid", "réglé", "settled", "acquitté"]):
            return "paid"

        # Partial payment
        if any(kw in status_str for kw in ["partiel", "partial"]):
            return "partial"

        # Overdue
        if any(kw in status_str for kw in ["retard", "overdue", "échu", "en retard"]):
            return "overdue"

        # Pending/waiting
        if any(kw in status_str for kw in ["attente", "pending", "en cours", "waiting"]):
            return "pending"

        # Reversed/refunded
        if any(kw in status_str for kw in ["annul", "reversed", "refund", "avoir", "remboursé"]):
            return "reversed"

        return "unpaid"


async def test_connection():
    """Test Odoo connection."""
    async with OdooClient() as client:
        print("Connected to Odoo successfully!")
        invoices = await client.get_invoices_list()
        print(f"Found {len(invoices)} invoices")
        for inv in invoices[:5]:
            print(f"  - {inv['invoice_number']}: {inv['amount']}€ - {inv['status']}")


if __name__ == "__main__":
    asyncio.run(test_connection())
