"""Odoo client for scraping invoices and documents using Playwright."""
import os
import re
import asyncio
from datetime import datetime
from pathlib import Path
from typing import Optional
from playwright.async_api import async_playwright, Page, Browser
from dotenv import load_dotenv

load_dotenv()

ODOO_URL = os.getenv("ODOO_URL", "https://dhl.antelopesbh.fr")
ODOO_USER = os.getenv("ODOO_USER", "")
ODOO_PASSWORD = os.getenv("ODOO_PASSWORD", "")
PDF_STORAGE_PATH = Path(os.getenv("PDF_STORAGE_PATH", "./data/pdfs"))


class OdooClient:
    """Client to scrape Odoo portal for invoices and PDFs."""

    def __init__(self):
        self.browser: Optional[Browser] = None
        self.page: Optional[Page] = None
        self.logged_in = False
        PDF_STORAGE_PATH.mkdir(parents=True, exist_ok=True)

    async def __aenter__(self):
        await self.connect()
        return self

    async def __aexit__(self, exc_type, exc_val, exc_tb):
        await self.disconnect()

    async def connect(self):
        """Initialize browser and login to Odoo."""
        playwright = await async_playwright().start()
        self.browser = await playwright.chromium.launch(headless=True)
        self.page = await self.browser.new_page()
        await self.login()

    async def disconnect(self):
        """Close browser connection."""
        if self.browser:
            await self.browser.close()

    async def login(self):
        """Login to Odoo portal."""
        if not self.page:
            raise RuntimeError("Browser not initialized")

        await self.page.goto(f"{ODOO_URL}/web/login")
        await self.page.fill('input[name="login"]', ODOO_USER)
        await self.page.fill('input[name="password"]', ODOO_PASSWORD)
        await self.page.click('button[type="submit"]')

        # Wait for redirect to portal or web interface
        await self.page.wait_for_load_state("networkidle")
        self.logged_in = True

    async def get_invoices_list(self, invoice_type: str = "all") -> list[dict]:
        """
        Scrape list of invoices from Odoo portal.

        Args:
            invoice_type: 'fret', 'fddq', or 'all'

        Returns:
            List of invoice dictionaries with basic info
        """
        if not self.page or not self.logged_in:
            raise RuntimeError("Not connected to Odoo")

        invoices = []

        # Navigate to portal invoices page
        await self.page.goto(f"{ODOO_URL}/my/invoices")
        await self.page.wait_for_load_state("networkidle")

        # Get all invoice rows
        invoice_elements = await self.page.query_selector_all("table tbody tr")

        for row in invoice_elements:
            try:
                # Extract invoice data from row
                cells = await row.query_selector_all("td")
                if len(cells) < 4:
                    continue

                invoice_link = await row.query_selector("a")
                if not invoice_link:
                    continue

                invoice_number = await invoice_link.inner_text()
                invoice_number = invoice_number.strip()

                # Filter by type if specified
                if invoice_type == "fret" and not invoice_number.startswith("DHL"):
                    continue
                if invoice_type == "fddq" and not invoice_number.startswith("FDDQ"):
                    continue

                # Get invoice URL
                href = await invoice_link.get_attribute("href")
                odoo_id = None
                if href:
                    match = re.search(r"/my/invoices/(\d+)", href)
                    if match:
                        odoo_id = int(match.group(1))

                # Extract other cells
                date_text = await cells[1].inner_text() if len(cells) > 1 else ""
                due_date_text = await cells[2].inner_text() if len(cells) > 2 else ""
                amount_text = await cells[3].inner_text() if len(cells) > 3 else ""
                status_text = await cells[4].inner_text() if len(cells) > 4 else ""

                invoices.append({
                    "invoice_number": invoice_number,
                    "odoo_id": odoo_id,
                    "invoice_date": self._parse_date(date_text),
                    "due_date": self._parse_date(due_date_text),
                    "amount": self._parse_amount(amount_text),
                    "status": self._parse_status(status_text),
                    "url": href
                })
            except Exception as e:
                print(f"Error parsing invoice row: {e}")
                continue

        return invoices

    async def get_invoice_details(self, odoo_id: int) -> dict:
        """
        Get detailed information about a specific invoice.

        Args:
            odoo_id: Odoo invoice ID

        Returns:
            Invoice details dictionary
        """
        if not self.page or not self.logged_in:
            raise RuntimeError("Not connected to Odoo")

        await self.page.goto(f"{ODOO_URL}/my/invoices/{odoo_id}")
        await self.page.wait_for_load_state("networkidle")

        details = {
            "odoo_id": odoo_id,
            "documents": [],
            "line_items": []
        }

        # Extract invoice header info
        header = await self.page.query_selector(".card-header, .o_portal_sidebar")
        if header:
            header_text = await header.inner_text()

            # Try to extract sequence number (for FRET invoices)
            seq_match = re.search(r"(SBHIR\d+)", header_text)
            if seq_match:
                details["sequence_number"] = seq_match.group(1)

            # Try to extract AWB (for FDDQ invoices)
            awb_match = re.search(r"AWB[:\s]*(\d{10})", header_text)
            if awb_match:
                details["awb_number"] = awb_match.group(1)

            # Try to extract DDQ reference
            ddq_match = re.search(r"(DDQ\d+-\d+)", header_text)
            if ddq_match:
                details["ddq_reference"] = ddq_match.group(1)

        # Extract attached documents
        doc_links = await self.page.query_selector_all('a[href*="/web/content/"]')
        for link in doc_links:
            doc_name = await link.inner_text()
            doc_href = await link.get_attribute("href")
            if doc_name and doc_href:
                doc_type = "OB" if "OB_" in doc_name or "OB " in doc_name else \
                           "IB" if "IB_" in doc_name or "IB " in doc_name else "OTHER"
                details["documents"].append({
                    "name": doc_name.strip(),
                    "url": doc_href,
                    "type": doc_type
                })

        return details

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
        if not self.page or not self.logged_in:
            raise RuntimeError("Not connected to Odoo")

        target_dir = PDF_STORAGE_PATH / subfolder if subfolder else PDF_STORAGE_PATH
        target_dir.mkdir(parents=True, exist_ok=True)
        target_path = target_dir / filename

        full_url = url if url.startswith("http") else f"{ODOO_URL}{url}"

        # Use the page's request context to download with session cookies
        response = await self.page.request.get(full_url)

        if response.ok:
            content = await response.body()
            with open(target_path, 'wb') as f:
                f.write(content)
            return str(target_path)
        else:
            raise Exception(f"Failed to download: HTTP {response.status}")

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
        for fmt in ["%d/%m/%Y", "%Y-%m-%d", "%d-%m-%Y"]:
            try:
                return datetime.strptime(date_str, fmt)
            except ValueError:
                continue
        return None

    def _parse_amount(self, amount_str: str) -> Optional[float]:
        """Parse amount string to float."""
        try:
            # Remove currency symbols and spaces
            cleaned = re.sub(r"[€$\s]", "", amount_str)
            # Handle European format (comma as decimal separator)
            cleaned = cleaned.replace(",", ".")
            # Take the last number if there are multiple
            numbers = re.findall(r"-?[\d.]+", cleaned)
            if numbers:
                return float(numbers[-1])
        except (ValueError, IndexError):
            pass
        return None

    def _parse_status(self, status_str: str) -> str:
        """Parse status string."""
        status_str = status_str.strip().lower()
        if "payé" in status_str or "paid" in status_str:
            return "paid"
        elif "en attente" in status_str or "pending" in status_str:
            return "pending"
        elif "retard" in status_str or "overdue" in status_str:
            return "overdue"
        return "unpaid"


async def test_connection():
    """Test Odoo connection."""
    async with OdooClient() as client:
        print("Connected to Odoo successfully!")
        invoices = await client.get_invoices_list()
        print(f"Found {len(invoices)} invoices")
        for inv in invoices[:5]:
            print(f"  - {inv['invoice_number']}: {inv['amount']}€")


if __name__ == "__main__":
    asyncio.run(test_connection())
