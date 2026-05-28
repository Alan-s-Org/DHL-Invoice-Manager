"""
Odoo API client using XML-RPC for invoice sync.
"""
import asyncio
import base64
import io
import zipfile
import logging
import os
import xmlrpc.client
from datetime import datetime, date
from typing import List, Dict, Any, Optional, Tuple
from pathlib import Path

logger = logging.getLogger("odoo-api")

# Default Odoo configuration
ODOO_URL = os.getenv("ODOO_URL", "https://dhl.antelopesbh.fr")
ODOO_DB = os.getenv("ODOO_DB", "irokoo-antelope-main-8818808")

# PDF storage directory
PDF_DIR = Path(os.getenv("PDF_DIR", "/app/data/pdfs"))


def _extract_main_pdf_from_zip(zip_bytes: bytes, invoice_number: str) -> Optional[bytes]:
    """Pull the main invoice PDF out of Odoo 19's portal ZIP bundle.

    The bundle contains the rendered report plus every linked attachment
    (declaration, AWB, etc.). Pick the one that matches the invoice number;
    fall back to a Facture/Invoice/Antelope-keyword PDF, then the largest PDF.
    """
    try:
        zf = zipfile.ZipFile(io.BytesIO(zip_bytes))
    except zipfile.BadZipFile:
        return None

    pdf_entries = [info for info in zf.infolist() if info.filename.lower().endswith('.pdf')]
    if not pdf_entries:
        return None

    inv_lower = invoice_number.lower()
    inv_normalized = inv_lower.replace('-', '').replace('_', '').replace(' ', '')

    def _normalized_name(info: zipfile.ZipInfo) -> str:
        return Path(info.filename).name.lower().replace('-', '').replace('_', '').replace(' ', '')

    # 1. Exact invoice number in the filename
    for info in pdf_entries:
        if inv_lower in Path(info.filename).name.lower():
            return zf.read(info)

    # 2. Dash/underscore-normalized invoice number
    for info in pdf_entries:
        if inv_normalized in _normalized_name(info):
            return zf.read(info)

    # 3. Looks like an invoice report (don't accept declaration/AWB filenames)
    attachment_kws = ('declaration', 'bordereau', 'ddq', 'awb', '_ob', '_ib')
    for info in pdf_entries:
        name = Path(info.filename).name.lower()
        if any(kw in name for kw in attachment_kws):
            continue
        if any(kw in name for kw in ('facture', 'invoice', 'antelope')):
            return zf.read(info)

    # 4. Largest PDF that doesn't look like a known attachment
    non_attachment = [
        info for info in pdf_entries
        if not any(kw in Path(info.filename).name.lower() for kw in attachment_kws)
    ]
    if non_attachment:
        biggest = max(non_attachment, key=lambda i: i.file_size)
        return zf.read(biggest)

    return None


class OdooAPIClient:
    """
    Odoo API client using XML-RPC.
    """

    def __init__(
        self,
        url: str = None,
        db: str = None,
        username: str = None,
        password: str = None
    ):
        """
        Initialize the Odoo API client.

        Args:
            url: Odoo server URL (default: from ODOO_URL env)
            db: Database name (default: from ODOO_DB env)
            username: Odoo username/email
            password: Odoo password
        """
        self.url = (url or ODOO_URL).rstrip('/')
        self.db = db or ODOO_DB
        self.username = username
        self.password = password
        self.uid = None
        self._odoo_version = None  # cached major version (lazy-loaded)

        # XML-RPC endpoints
        self.common = xmlrpc.client.ServerProxy(f'{self.url}/xmlrpc/2/common')
        self.models = xmlrpc.client.ServerProxy(f'{self.url}/xmlrpc/2/object')

    def get_server_version(self) -> int:
        """Return the Odoo major version (e.g. 16, 17, 18, 19). 0 if unknown.

        Cached on first call.
        """
        if self._odoo_version is not None:
            return self._odoo_version
        try:
            info = self.common.version()
            serie = info.get('server_serie') or info.get('server_version') or ''
            major = int(serie.split('.')[0])
            self._odoo_version = major
            logger.info(f"[ODOO-API] Detected Odoo version: {serie}")
            return major
        except Exception as e:
            logger.warning(f"[ODOO-API] Could not detect Odoo version: {e}")
            self._odoo_version = 0
            return 0

    def authenticate(self) -> int:
        """
        Authenticate with Odoo and get user ID.

        Returns:
            User ID if successful

        Raises:
            Exception if authentication fails
        """
        logger.info(f"[ODOO-API] Authenticating {self.username} on {self.db}...")

        self.uid = self.common.authenticate(
            self.db,
            self.username,
            self.password,
            {}
        )

        if not self.uid:
            raise Exception(f"Authentication failed for {self.username}")

        logger.info(f"[ODOO-API] Authenticated as user {self.uid}")
        return self.uid

    def _execute(self, model: str, method: str, *args, **kwargs) -> Any:
        """Execute an Odoo API method."""
        if not self.uid:
            self.authenticate()

        return self.models.execute_kw(
            self.db,
            self.uid,
            self.password,
            model,
            method,
            args,
            kwargs
        )

    def get_invoices(
        self,
        invoice_type: str = "all",
        since_date: date = None,
        limit: int = None
    ) -> List[Dict[str, Any]]:
        """
        Get invoices from Odoo.

        Args:
            invoice_type: 'fret' (DHL/RDHL), 'fddq', or 'all'
            since_date: Only get invoices after this date
            limit: Maximum number of invoices to return

        Returns:
            List of invoice dictionaries
        """
        # Build domain filter
        domain = [
            # Only posted (confirmed) invoices — exclude drafts and cancelled
            ['state', '=', 'posted'],
            # Only customer invoices and credit notes — exclude vendor bills, journal entries
            ['move_type', 'in', ['out_invoice', 'out_refund']],
        ]

        # Filter by invoice type based on name pattern
        if invoice_type == "fret":
            # DHL or RDHL invoices
            domain.append('|')
            domain.append(['name', '=like', 'DHL%'])
            domain.append(['name', '=like', 'RDHL%'])
        elif invoice_type == "fddq":
            domain.append(['name', '=like', 'FDDQ%'])
        # 'all' = no name filter

        # Filter by date
        if since_date:
            domain.append(['invoice_date', '>', since_date.isoformat()])

        # Sort by date descending (newest first)
        kwargs = {
            'fields': [
                'id',
                'name',
                'invoice_date',
                'invoice_date_due',
                'amount_total',
                'payment_state',
                'state',
            ],
            'order': 'invoice_date desc',
        }

        if limit:
            kwargs['limit'] = limit

        logger.info(f"[ODOO-API] Fetching {invoice_type} invoices (since={since_date}, limit={limit})...")

        invoices = self._execute('account.move', 'search_read', domain, **kwargs)

        logger.info(f"[ODOO-API] Found {len(invoices)} {invoice_type} invoices")

        # Transform to match existing format
        result = []
        for inv in invoices:
            result.append({
                'odoo_id': inv['id'],
                'invoice_number': inv['name'],
                'invoice_date': self._parse_date(inv.get('invoice_date')),
                'due_date': self._parse_date(inv.get('invoice_date_due')),
                'amount': float(inv.get('amount_total', 0)),
                'status': self._map_payment_state(inv.get('payment_state')),
                'odoo_status': inv.get('payment_state'),
            })

        return result

    def lookup_invoices_by_name(self, invoice_numbers: List[str]) -> Dict[str, Dict]:
        """
        Look up invoices in Odoo by their name (invoice number).
        Used to backfill odoo_id for invoices that were imported from PDFs.

        Args:
            invoice_numbers: List of invoice number strings (e.g. ['DHL25-01-001', 'FDDQ-123'])

        Returns:
            Dict mapping invoice_number -> {'odoo_id': int, 'status': str, 'odoo_status': str}
        """
        if not invoice_numbers:
            return {}

        # Build OR domain: name = X OR name = Y OR ...
        domain = [
            ['state', '=', 'posted'],
            ['move_type', 'in', ['out_invoice', 'out_refund']],
        ]
        if len(invoice_numbers) == 1:
            domain.append(['name', '=', invoice_numbers[0]])
        else:
            or_parts = ['|'] * (len(invoice_numbers) - 1)
            for name in invoice_numbers:
                or_parts.append(['name', '=', name])
            domain = domain + or_parts

        invoices = self._execute(
            'account.move', 'search_read', domain,
            fields=['id', 'name', 'payment_state'],
        )

        result = {}
        for inv in invoices:
            result[inv['name']] = {
                'odoo_id': inv['id'],
                'status': self._map_payment_state(inv.get('payment_state')),
                'odoo_status': inv.get('payment_state'),
            }

        logger.info(f"[ODOO-API] Looked up {len(invoice_numbers)} invoice names, found {len(result)} in Odoo")
        return result

    def get_invoice_attachments(self, invoice_id: int) -> List[Dict[str, Any]]:
        """
        Get all attachments for an invoice.

        Args:
            invoice_id: Odoo invoice ID

        Returns:
            List of attachment metadata
        """
        attachments = self._execute(
            'ir.attachment',
            'search_read',
            [
                ['res_model', '=', 'account.move'],
                ['res_id', '=', invoice_id],
            ],
            fields=['id', 'name', 'mimetype', 'file_size'],
        )

        return attachments

    def download_attachment(self, attachment_id: int) -> Optional[bytes]:
        """
        Download attachment content.

        Args:
            attachment_id: Odoo attachment ID

        Returns:
            File content as bytes, or None if failed
        """
        try:
            result = self._execute(
                'ir.attachment',
                'read',
                [attachment_id],
                fields=['datas'],
            )

            if result and result[0].get('datas'):
                return base64.b64decode(result[0]['datas'])

        except Exception as e:
            logger.error(f"[ODOO-API] Failed to download attachment {attachment_id}: {e}")

        return None

    def get_invoice_with_attachments(
        self,
        invoice_id: int
    ) -> Tuple[Dict[str, Any], List[Dict[str, Any]]]:
        """
        Get invoice details and all its attachments.

        Args:
            invoice_id: Odoo invoice ID

        Returns:
            Tuple of (invoice_data, attachments_list)
        """
        # Get invoice details
        invoices = self._execute(
            'account.move',
            'read',
            [invoice_id],
            fields=[
                'id', 'name', 'invoice_date', 'invoice_date_due',
                'amount_total', 'payment_state', 'partner_id',
            ],
        )

        invoice = invoices[0] if invoices else None

        # Get attachments
        attachments = self.get_invoice_attachments(invoice_id)

        return invoice, attachments

    def download_invoice_pdf(
        self,
        invoice_id: int,
        invoice_number: str,
        subfolder: str = None
    ) -> Optional[str]:
        """
        Download the main invoice PDF.

        Args:
            invoice_id: Odoo invoice ID
            invoice_number: Invoice number for filename
            subfolder: Optional subfolder (e.g., 'fret' or 'fddq')

        Returns:
            Path to downloaded PDF, or None if failed
        """
        attachments = self.get_invoice_attachments(invoice_id)
        pdf_atts = [a for a in attachments if a.get('mimetype') == 'application/pdf']

        # Match the main invoice PDF strictly. Picking "any PDF" silently grabs
        # supplementary docs (customs declarations, AWBs) and serves them as the
        # invoice — see the Antelope FDDQ bug. If no attachment clearly matches,
        # the caller should fall back to portal report rendering instead.
        inv_lower = invoice_number.lower()
        inv_normalized = inv_lower.replace('-', '').replace('_', '').replace(' ', '')

        def _normalize(s: str) -> str:
            return s.lower().replace('-', '').replace('_', '').replace(' ', '')

        invoice_pdf = next((a for a in pdf_atts if inv_lower in a['name'].lower()), None)

        if not invoice_pdf:
            invoice_pdf = next(
                (a for a in pdf_atts if inv_normalized in _normalize(a['name'])),
                None,
            )

        if not invoice_pdf:
            logger.warning(f"[ODOO-API] No PDF attachment matched invoice {invoice_number}")
            return None

        # Download content
        content = self.download_attachment(invoice_pdf['id'])
        if not content:
            return None

        # Save to file
        if subfolder:
            save_dir = PDF_DIR / subfolder / invoice_number
        else:
            save_dir = PDF_DIR / invoice_number

        save_dir.mkdir(parents=True, exist_ok=True)
        save_path = save_dir / f"{invoice_number}.pdf"

        save_path.write_bytes(content)
        logger.info(f"[ODOO-API] Saved {invoice_number}.pdf ({len(content)} bytes)")

        return str(save_path)

    def download_all_attachments(
        self,
        invoice_id: int,
        invoice_number: str,
        subfolder: str = None
    ) -> Dict[str, str]:
        """
        Download all PDF attachments for an invoice.

        Args:
            invoice_id: Odoo invoice ID
            invoice_number: Invoice number for folder naming
            subfolder: Optional subfolder

        Returns:
            Dict mapping attachment name -> saved path
        """
        attachments = self.get_invoice_attachments(invoice_id)
        result = {}

        if subfolder:
            save_dir = PDF_DIR / subfolder / invoice_number
        else:
            save_dir = PDF_DIR / invoice_number

        save_dir.mkdir(parents=True, exist_ok=True)

        for att in attachments:
            if att['mimetype'] != 'application/pdf':
                continue

            content = self.download_attachment(att['id'])
            if not content:
                continue

            # Sanitize filename
            filename = att['name'].replace('/', '_').replace('\\', '_')
            save_path = save_dir / filename

            save_path.write_bytes(content)
            result[att['name']] = str(save_path)

            logger.debug(f"[ODOO-API] Saved {filename} ({len(content)} bytes)")

        return result

    def ensure_invoice_access_token(self, invoice_id: int) -> Optional[str]:
        """Read or generate an access_token for an account.move."""
        try:
            invoices = self._execute(
                'account.move', 'read', [invoice_id],
                fields=['access_token'],
            )
            token = invoices[0].get('access_token') if invoices else None
            if token:
                return token
            self._execute('account.move', '_portal_ensure_token', [[invoice_id]])
            invoices = self._execute(
                'account.move', 'read', [invoice_id],
                fields=['access_token'],
            )
            return invoices[0].get('access_token') if invoices else None
        except Exception as e:
            logger.warning(f"[ODOO-API] Could not get/generate access_token for invoice {invoice_id}: {e}")
            return None

    def render_portal_invoice_pdf(
        self,
        invoice_id: int,
        invoice_number: str,
        subfolder: str = None,
    ) -> Optional[str]:
        """Render the main Antelope invoice PDF via the Odoo portal.

        Mirrors the exact request the browser makes when the user clicks
        "Télécharger" on /my/invoices/<id>: an unauthenticated GET with just
        the per-invoice access_token plus browser-y headers. Antelope's
        Odoo 19 returns a single merged PDF for this; if it ever returns a
        ZIP bundle (older response format), we extract the main invoice PDF
        from it.
        """
        import requests as http_requests

        access_token = self.ensure_invoice_access_token(invoice_id)
        if not access_token:
            logger.warning(f"[ODOO-API] No access_token for invoice {invoice_id}, cannot render portal PDF")
            return None

        url = f"{self.url}/my/invoices/{invoice_id}"
        params = {
            'access_token': access_token,
            'report_type': 'pdf',
            'download': 'true',
        }
        headers = {
            'User-Agent': (
                'Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 '
                '(KHTML, like Gecko) Version/17.0 Safari/605.1.15'
            ),
            'Accept': 'application/pdf,*/*;q=0.8',
            'Accept-Language': 'fr-FR,fr;q=0.9,en;q=0.8',
            'Referer': f"{self.url}/my/invoices/{invoice_id}?access_token={access_token}",
        }

        try:
            response = http_requests.get(
                url, params=params, headers=headers, timeout=60, allow_redirects=True
            )
        except Exception as e:
            logger.warning(f"[ODOO-API] Portal PDF request failed for invoice {invoice_id}: {e}")
            return None

        if response.status_code != 200:
            logger.warning(
                f"[ODOO-API] Portal PDF returned HTTP {response.status_code} for invoice {invoice_id} "
                f"(final URL: {response.url})"
            )
            return None

        content = response.content
        content_type = response.headers.get('Content-Type', '').lower()

        if content.startswith(b'%PDF'):
            pdf_bytes = content
        elif content.startswith(b'PK\x03\x04'):
            pdf_bytes = _extract_main_pdf_from_zip(content, invoice_number)
            if not pdf_bytes:
                logger.warning(
                    f"[ODOO-API] ZIP bundle from portal for invoice {invoice_id} "
                    f"({len(content)} bytes) had no main invoice PDF inside"
                )
                return None
            logger.info(
                f"[ODOO-API] Extracted main invoice PDF from portal ZIP bundle "
                f"for {invoice_number} ({len(pdf_bytes)} of {len(content)} bytes)"
            )
        else:
            logger.warning(
                f"[ODOO-API] Portal did not return a PDF or ZIP for invoice {invoice_id} "
                f"(content-type='{content_type}', size={len(content)}, "
                f"head={content[:16]!r})"
            )
            return None

        if subfolder:
            save_dir = PDF_DIR / subfolder / invoice_number
        else:
            save_dir = PDF_DIR / invoice_number
        save_dir.mkdir(parents=True, exist_ok=True)
        save_path = save_dir / f"{invoice_number}.pdf"
        save_path.write_bytes(pdf_bytes)
        logger.info(f"[ODOO-API] Saved portal-rendered PDF for {invoice_number} ({len(pdf_bytes)} bytes)")
        return str(save_path)

    def _log_payment_html_diagnostics(self, page_html: str, invoice_id: int) -> None:
        """Dump structured info about the o_payment_form contents so we can
        identify which attribute Odoo 19 actually uses for payment_method_id."""
        import re
        form_open = re.search(r'<form[^>]*o_payment_form[^>]*>', page_html)
        if not form_open:
            logger.error(f"[ODOO-API] No o_payment_form in portal HTML (length={len(page_html)})")
            return
        start = form_open.start()
        # Grab up to ~5kb of the form body for inspection
        snippet = page_html[start:start + 5000]
        # Walk the snippet to the matching </form> if we can find one nearby
        end_match = re.search(r'</form>', snippet)
        if end_match:
            snippet = snippet[:end_match.end()]
        logger.error(f"[ODOO-API] o_payment_form contents (truncated to {len(snippet)} chars):\n{snippet}")

        # Highlight any element that looks like it carries the method id
        method_hints = re.findall(
            r'<(?:input|label|div|span|button)[^>]*(?:method[_-]?id|payment[_-]?method|provider[_-]?code)[^>]*>',
            snippet, re.IGNORECASE,
        )
        for hint in method_hints[:20]:
            logger.error(f"[ODOO-API] method-related element: {hint[:300]}")

        # Anything with 'payzen' / 'lyra' to confirm provider rendering
        provider_hits = re.findall(r'(?i)(?:payzen|lyra)[^"\'<>]{0,80}', snippet)
        for hit in provider_hits[:5]:
            logger.error(f"[ODOO-API] provider hit: {hit[:200]}")

    def _discover_payment_config(self, invoice_id: int) -> Optional[Dict[str, Any]]:
        """Look up provider_id, payment_method_id, amount and currency for an
        invoice via XML-RPC instead of scraping the portal HTML.

        Needed on Odoo 17+, where the payment form is rendered client-side by
        OWL and the legacy data-payment-option-id attribute isn't in the
        initial HTML response.
        """
        try:
            invoices = self._execute(
                'account.move', 'read', [invoice_id],
                fields=['amount_residual', 'currency_id', 'company_id', 'name'],
            )
        except Exception as e:
            logger.error(f"[ODOO-API] Could not read invoice {invoice_id}: {e}")
            return None
        if not invoices:
            return None
        inv = invoices[0]

        amount = float(inv.get('amount_residual') or 0)
        currency = inv.get('currency_id')
        currency_id = currency[0] if isinstance(currency, (list, tuple)) and currency else None
        company = inv.get('company_id')
        company_id = company[0] if isinstance(company, (list, tuple)) and company else None

        if amount <= 0:
            logger.warning(f"[ODOO-API] Invoice {invoice_id} has amount_residual={amount} — nothing to pay")
            return None

        provider_domain = [['state', 'in', ['enabled', 'test']]]
        if company_id:
            provider_domain.append(['company_id', '=', company_id])
        try:
            providers = self._execute(
                'payment.provider', 'search_read', provider_domain,
                fields=['id', 'code', 'name', 'state'],
            )
        except Exception as e:
            logger.error(f"[ODOO-API] payment.provider search failed: {e}")
            return None
        if not providers:
            logger.error(f"[ODOO-API] No enabled payment.provider for invoice {invoice_id}")
            return None

        # Prefer PayZen (legacy code 'payzen' or 'authorize_payzen'); fall back to first enabled
        def is_payzen(p):
            code = (p.get('code') or '').lower()
            name = (p.get('name') or '').lower()
            return 'payzen' in code or 'payzen' in name or 'lyra' in code or 'lyra' in name
        provider = next((p for p in providers if is_payzen(p)), providers[0])
        provider_id = provider['id']
        logger.info(
            f"[ODOO-API] Selected payment provider id={provider_id} "
            f"code={provider.get('code')!r} name={provider.get('name')!r}"
        )

        try:
            methods = self._execute(
                'payment.method', 'search_read',
                [
                    ['provider_ids', 'in', [provider_id]],
                    ['active', '=', True],
                ],
                fields=['id', 'name', 'code'],
            )
        except Exception as e:
            logger.error(f"[ODOO-API] payment.method search failed: {e}")
            return None
        if not methods:
            logger.error(f"[ODOO-API] No active payment.method for provider {provider_id}")
            return None

        def is_card(m):
            code = (m.get('code') or '').lower()
            name = (m.get('name') or '').lower()
            return code in ('card', 'unknown') or 'card' in name or 'carte' in name
        method = next((m for m in methods if is_card(m)), methods[0])
        payment_method_id = method['id']
        logger.info(
            f"[ODOO-API] Selected payment method id={payment_method_id} "
            f"code={method.get('code')!r} name={method.get('name')!r}"
        )

        return {
            'provider_id': provider_id,
            'payment_method_id': payment_method_id,
            'amount': amount,
            'currency_id': currency_id,
            'invoice_name': inv.get('name'),
        }

    def get_payment_link(self, invoice_id: int, app_return_url: str = None) -> Optional[Dict[str, Any]]:
        """
        Create a payment transaction in Odoo and get the PayZen redirect form.

        Replicates what the browser does when clicking "Payer" on the Odoo portal:
        1. Get invoice access_token via XML-RPC
        2. Discover provider_id / payment_method_id (XML-RPC on Odoo 17+,
           HTML scrape on Odoo ≤16)
        3. Authenticate to Odoo web session via HTTP
        4. POST to /invoice/transaction/{id} to create the transaction
        5. Return the redirect_form_html for the frontend to auto-submit

        Args:
            invoice_id: Odoo invoice ID (account.move)
            app_return_url: If set, override landing_route to redirect back to our app

        Returns:
            Dict with 'redirect_form_html' or 'redirect_url', or None if failed
        """
        import requests as http_requests
        import re

        try:
            odoo_version = self.get_server_version()
            new_api = odoo_version >= 17  # provider_id + payment_method_id, strict kwargs

            # Step 1: Get / generate invoice access_token via XML-RPC
            access_token = self.ensure_invoice_access_token(invoice_id)
            if not access_token:
                logger.error(f"[ODOO-API] No access_token for invoice {invoice_id}")
                return None
            logger.info(f"[ODOO-API] Got access_token={access_token[:8]}... for invoice {invoice_id}")

            # Step 2: Authenticate to Odoo web session
            session = http_requests.Session()
            auth_response = session.post(
                f'{self.url}/web/session/authenticate',
                json={
                    'jsonrpc': '2.0',
                    'method': 'call',
                    'params': {
                        'db': self.db,
                        'login': self.username,
                        'password': self.password,
                    }
                },
                headers={'Content-Type': 'application/json'},
                timeout=30,
            )

            if auth_response.status_code != 200:
                logger.error(f"[ODOO-API] Web auth failed: HTTP {auth_response.status_code}")
                return None

            auth_data = auth_response.json()
            if auth_data.get('error'):
                logger.error(f"[ODOO-API] Web auth error: {auth_data['error']}")
                return None

            logger.info(f"[ODOO-API] Odoo web session authenticated")

            # Step 3: Discover provider_id / payment_method_id / amount / currency.
            # The portal page at /my/invoices/<id>?access_token=... is rendered
            # server-side by Odoo with sudo, so it embeds the provider and method
            # data even for portal-only users who can't read payment.provider via
            # XML-RPC. So: fetch the portal HTML first, fall back to XML-RPC
            # discovery only when scraping fails (admin users / templates we don't
            # recognise).
            landing_route = f"/my/invoices/{invoice_id}?access_token={access_token}"
            transaction_route = f"/invoice/transaction/{invoice_id}"

            provider_id = None
            payment_method_id = None
            amount = None
            currency_id = None

            portal_url = f"{self.url}/my/invoices/{invoice_id}?access_token={access_token}"
            page_response = session.get(portal_url, timeout=30)
            page_html = page_response.text if page_response.status_code == 200 else ''
            if page_response.status_code != 200:
                logger.warning(f"[ODOO-API] Portal page fetch returned HTTP {page_response.status_code}")

            # Odoo 19 routes default to csrf=True — extract the per-session csrf_token
            # from the page's `var odoo = { csrf_token: "..." }` script so we can
            # include it in the JSON-RPC body, matching what the browser does.
            csrf_token = None
            if page_html:
                m = re.search(r'csrf_token\s*:\s*["\']([^"\']+)["\']', page_html)
                if m:
                    csrf_token = m.group(1)
                    logger.info(f"[ODOO-API] Extracted csrf_token={csrf_token[:12]}...")
                else:
                    logger.warning("[ODOO-API] csrf_token not found in portal HTML")

            if page_html:
                # Odoo 17+ emits data-provider-id; Odoo ≤16 used data-payment-option-id.
                m = re.search(r'data-provider-id=["\'](\d+)["\']', page_html)
                if m:
                    provider_id = int(m.group(1))
                if not provider_id:
                    m = re.search(r'data-payment-option-id=["\'](\d+)["\']', page_html)
                    if m:
                        provider_id = int(m.group(1))

                # Try every attribute scheme Odoo 16–19 has shipped for the method id.
                # The Odoo 19 portal radio template may render the id encoded into a
                # DOM id (e.g. id="o_payment_method_75") rather than a data- attribute.
                for pattern in (
                    r'data-payment-method-id=["\'](\d+)["\']',
                    r'data-payment_method_id=["\'](\d+)["\']',
                    r'data-pm-id=["\'](\d+)["\']',
                    r'data-payment-method=["\'](\d+)["\']',
                    r'data-method-id=["\'](\d+)["\']',
                    r'id=["\']o_payment_method_(\d+)["\']',
                    r'id=["\']payment_method_(\d+)["\']',
                    r'name=["\']payment_method_id["\'][^>]*value=["\'](\d+)["\']',
                    r'value=["\'](\d+)["\'][^>]*name=["\']payment_method_id["\']',
                    r'"payment_method_id"\s*:\s*(\d+)',
                    r"'payment_method_id'\s*:\s*(\d+)",
                ):
                    m = re.search(pattern, page_html)
                    if m:
                        payment_method_id = int(m.group(1))
                        break

                m = re.search(r'data-amount=["\']([0-9.]+)["\']', page_html)
                if m:
                    amount = float(m.group(1))

                m = re.search(r'data-currency-id=["\'](\d+)["\']', page_html)
                if m:
                    currency_id = int(m.group(1))

                m = re.search(r'data-transaction-route=["\']([^"\']+)["\']', page_html)
                if m:
                    transaction_route = m.group(1)

                m = re.search(r'data-landing-route=["\']([^"\']+)["\']', page_html)
                if m:
                    landing_route = m.group(1)

                logger.info(
                    f"[ODOO-API] Portal HTML scrape: provider_id={provider_id}, "
                    f"payment_method_id={payment_method_id}, amount={amount}, "
                    f"currency_id={currency_id}, route={transaction_route}"
                )

                # If anything is missing, log structured diagnostics about what the
                # portal HTML actually contains so we can identify the new template.
                if not provider_id or amount is None or (new_api and not payment_method_id):
                    self._log_payment_html_diagnostics(page_html, invoice_id)

            # If HTML scrape couldn't find what we need, try XML-RPC discovery.
            # This only works for users with payment.provider read access (admins);
            # portal-only users will fail here and we surface a clean error.
            if not provider_id or amount is None or (new_api and not payment_method_id):
                logger.warning(
                    "[ODOO-API] HTML scrape incomplete — trying XML-RPC discovery as backup"
                )
                config = self._discover_payment_config(invoice_id)
                if config:
                    provider_id = provider_id or config['provider_id']
                    payment_method_id = payment_method_id or config['payment_method_id']
                    if amount is None:
                        amount = config['amount']
                    currency_id = currency_id or config['currency_id']
                else:
                    form_tag = re.search(r'<form[^>]*o_payment_form[^>]*>', page_html or '')
                    if form_tag:
                        logger.error(f"[ODOO-API] o_payment_form tag: {form_tag.group(0)[:500]}")
                    else:
                        logger.error(
                            f"[ODOO-API] No o_payment_form in portal HTML (length="
                            f"{len(page_html)} chars). The portal template may have "
                            f"changed in this Odoo version or this user can't see "
                            f"payment options on the invoice."
                        )
                    return None

            # Default amount fallback: read amount_residual via XML-RPC if HTML lacked it
            if amount is None:
                try:
                    inv_rows = self._execute(
                        'account.move', 'read', [invoice_id],
                        fields=['amount_residual', 'currency_id'],
                    )
                    if inv_rows:
                        amount = float(inv_rows[0].get('amount_residual') or 0)
                        if not currency_id and inv_rows[0].get('currency_id'):
                            currency_id = inv_rows[0]['currency_id'][0]
                except Exception as e:
                    logger.error(f"[ODOO-API] Could not read invoice amount: {e}")
                    return None
            if not amount or amount <= 0:
                logger.error(f"[ODOO-API] Invoice {invoice_id} has no positive amount to pay")
                return None

            if app_return_url:
                landing_route = app_return_url
                logger.info(f"[ODOO-API] Overriding landing_route to: {app_return_url}")

            # Build payload: Odoo 17+ uses provider_id + payment_method_id and
            # rejects any other kwargs via _validate_transaction_kwargs. Odoo ≤16
            # uses payment_option_id + currency_id.
            if new_api:
                if not payment_method_id:
                    logger.warning(
                        "[ODOO-API] No payment_method_id in HTML; posting with "
                        "provider_id only — Odoo's response will reveal whether "
                        "the method is required."
                    )
                # Match the browser's payload exactly. Captured from DevTools on
                # Antelope's Odoo 19 instance:
                #   {provider_id, payment_method_id, token_id=None, amount, flow,
                #    tokenization_requested, landing_route, is_validation,
                #    access_token, csrf_token}
                tx_params = {
                    'provider_id': provider_id,
                    'payment_method_id': payment_method_id,
                    'token_id': None,
                    'amount': amount,
                    'flow': 'redirect',
                    'tokenization_requested': False,
                    'landing_route': landing_route,
                    'is_validation': False,
                    'access_token': access_token,
                }
                if csrf_token:
                    tx_params['csrf_token'] = csrf_token
                logger.info(
                    f"[ODOO-API] Odoo {odoo_version} payment params: "
                    f"provider_id={provider_id}, payment_method_id={payment_method_id}, "
                    f"amount={amount}, csrf_token={'set' if csrf_token else 'MISSING'}, "
                    f"route={transaction_route}"
                )
            else:
                tx_params = {
                    'payment_option_id': provider_id,
                    'amount': amount,
                    'currency_id': currency_id,
                    'token_id': False,
                    'flow': 'redirect',
                    'tokenization_requested': False,
                    'landing_route': landing_route,
                    'access_token': access_token,
                }
                logger.info(
                    f"[ODOO-API] Legacy Odoo {odoo_version} payment params: "
                    f"payment_option_id={provider_id}, amount={amount}, "
                    f"currency_id={currency_id}, route={transaction_route}"
                )

            # Step 4: Create the payment transaction (JSON-RPC, same as clicking "Payer")
            tx_response = session.post(
                f'{self.url}{transaction_route}',
                json={
                    'jsonrpc': '2.0',
                    'method': 'call',
                    'params': tx_params,
                },
                headers={'Content-Type': 'application/json'},
                timeout=30,
            )

            if tx_response.status_code != 200:
                logger.error(
                    f"[ODOO-API] Transaction creation failed: HTTP {tx_response.status_code}, "
                    f"body: {tx_response.text[:500]}"
                )
                return None

            tx_data = tx_response.json()

            if tx_data.get('error'):
                error_data = tx_data['error'].get('data', {}) or {}
                error_msg = error_data.get('message') or str(tx_data['error'])
                error_debug = error_data.get('debug', '')[:500] if error_data.get('debug') else ''
                logger.error(f"[ODOO-API] Transaction error: {error_msg}")
                if error_debug:
                    logger.error(f"[ODOO-API] Transaction error debug: {error_debug}")
                return None

            result = tx_data.get('result', {})
            redirect_form_html = result.get('redirect_form_html')

            if redirect_form_html:
                # Log the vads_url_return for debugging (Odoo handles PayZen return
                # processing via its own controller, then redirects to our landing_route)
                vads_return_match = re.search(r'name="vads_url_return"\s*value="([^"]*)"', redirect_form_html)
                if vads_return_match:
                    logger.info(f"[ODOO-API] PayZen vads_url_return = {vads_return_match.group(1)}")

                logger.info(f"[ODOO-API] Got PayZen redirect form ({len(redirect_form_html)} chars)")
                return {'redirect_form_html': redirect_form_html}

            # Some providers return a redirect URL instead of form
            redirect_url = result.get('redirect_url')
            if redirect_url:
                logger.info(f"[ODOO-API] Got redirect URL: {redirect_url}")
                return {'redirect_url': redirect_url}

            logger.warning(f"[ODOO-API] Transaction created but no redirect data. Result keys: {list(result.keys())}")
            logger.debug(f"[ODOO-API] Full transaction result: {result}")
            return None

        except Exception as e:
            logger.error(f"[ODOO-API] Payment transaction creation failed for invoice {invoice_id}: {e}")
            return None

    def get_overdue_payment_link(self, app_return_url: str = None) -> Optional[Dict[str, Any]]:
        """Create a group payment transaction for all overdue invoices and
        return the PayZen redirect form.

        Mirrors the browser flow on /my/invoices/overdue: Odoo aggregates the
        logged-in partner's overdue invoices into a single account.payment.group
        when that page is rendered, exposes the form data via data-attributes
        (data-transaction-route="/invoice/transaction/overdue",
        data-payment-reference, data-amount, data-provider-id,
        data-payment-option-id), and the "Payer" button posts a strict-whitelist
        JSON-RPC payload to that route.

        Returns dict with 'redirect_form_html' on success, or None on failure.
        """
        import requests as http_requests
        import re

        try:
            # Step 1: Authenticate to Odoo web session
            session = http_requests.Session()
            auth_response = session.post(
                f'{self.url}/web/session/authenticate',
                json={
                    'jsonrpc': '2.0',
                    'method': 'call',
                    'params': {
                        'db': self.db,
                        'login': self.username,
                        'password': self.password,
                    }
                },
                headers={'Content-Type': 'application/json'},
                timeout=30,
            )

            if auth_response.status_code != 200:
                logger.error(f"[ODOO-API] Group pay: web auth failed HTTP {auth_response.status_code}")
                return None

            auth_data = auth_response.json()
            if auth_data.get('error'):
                logger.error(f"[ODOO-API] Group pay: web auth error: {auth_data['error']}")
                return None

            # Step 2: Fetch /my/invoices/overdue to harvest form data.
            # Visiting this page server-side creates an account.payment.group
            # covering every overdue residual for the logged-in partner.
            overdue_url = f"{self.url}/my/invoices/overdue"
            page_response = session.get(overdue_url, timeout=30)
            if page_response.status_code != 200:
                logger.error(f"[ODOO-API] Group pay: overdue page returned HTTP {page_response.status_code}")
                return None

            page_html = page_response.text

            # CSRF token from the page's `odoo = { csrf_token: "..." }` snippet
            csrf_token = None
            m = re.search(r'csrf_token\s*:\s*["\']([^"\']+)["\']', page_html)
            if m:
                csrf_token = m.group(1)

            # Extract form data-attributes
            provider_id = None
            payment_method_id = None
            amount = None
            payment_reference = None
            transaction_route = "/invoice/transaction/overdue"
            landing_route = "/my/invoices/"

            m = re.search(r'data-provider-id=["\'](\d+)["\']', page_html)
            if m:
                provider_id = int(m.group(1))

            for pattern in (
                r'data-payment-option-id=["\'](\d+)["\']',
                r'id=["\']o_payment_method_(\d+)["\']',
                r'data-payment-method-id=["\'](\d+)["\']',
            ):
                m = re.search(pattern, page_html)
                if m:
                    payment_method_id = int(m.group(1))
                    break

            m = re.search(r'data-amount=["\']([0-9.]+)["\']', page_html)
            if m:
                amount = float(m.group(1))

            m = re.search(r'data-payment-reference=["\']([^"\']+)["\']', page_html)
            if m:
                payment_reference = m.group(1)

            m = re.search(r'data-transaction-route=["\']([^"\']+)["\']', page_html)
            if m:
                transaction_route = m.group(1)

            m = re.search(r'data-landing-route=["\']([^"\']+)["\']', page_html)
            if m:
                landing_route = m.group(1)

            logger.info(
                f"[ODOO-API] Group pay scrape: ref={payment_reference!r}, amount={amount}, "
                f"provider_id={provider_id}, payment_method_id={payment_method_id}, "
                f"route={transaction_route}, csrf={'set' if csrf_token else 'MISSING'}"
            )

            if not provider_id or amount is None or not payment_reference:
                # Most common cause: no overdue invoices for this partner, so
                # the page rendered an empty state without the o_payment_form.
                form_present = '<form' in page_html and 'o_payment_form' in page_html
                logger.warning(
                    f"[ODOO-API] Group pay: o_payment_form not fully populated "
                    f"(form_present={form_present}). No overdue invoices to pay?"
                )
                return None

            if amount <= 0:
                logger.warning(f"[ODOO-API] Group pay: amount {amount} is non-positive, nothing to pay")
                return None

            if app_return_url:
                landing_route = app_return_url
                logger.info(f"[ODOO-API] Group pay: overriding landing_route to {app_return_url}")

            # Step 3: POST the strict-whitelist JSON-RPC payload
            # /invoice/transaction/overdue rejects access_token, currency_id,
            # payment_option_id, partner_id — only the keys below survive.
            tx_params = {
                'payment_reference': payment_reference,
                'flow': 'redirect',
                'tokenization_requested': False,
                'landing_route': landing_route,
                'amount': amount,
                'provider_id': provider_id,
                'payment_method_id': payment_method_id,
                'token_id': None,
            }
            if csrf_token:
                tx_params['csrf_token'] = csrf_token

            tx_response = session.post(
                f'{self.url}{transaction_route}',
                json={
                    'jsonrpc': '2.0',
                    'method': 'call',
                    'params': tx_params,
                    'id': 1,
                },
                headers={'Content-Type': 'application/json'},
                timeout=30,
            )

            if tx_response.status_code != 200:
                logger.error(
                    f"[ODOO-API] Group pay transaction HTTP {tx_response.status_code}: "
                    f"{tx_response.text[:500]}"
                )
                return None

            tx_data = tx_response.json()
            if tx_data.get('error'):
                error_data = tx_data['error'].get('data', {}) or {}
                logger.error(
                    f"[ODOO-API] Group pay error: "
                    f"{error_data.get('message') or tx_data['error']}"
                )
                return None

            result = tx_data.get('result', {}) or {}
            redirect_form_html = result.get('redirect_form_html')
            if redirect_form_html:
                logger.info(
                    f"[ODOO-API] Group pay redirect form ({len(redirect_form_html)} chars), "
                    f"reference={result.get('reference')}, amount={result.get('amount')}"
                )
                return {
                    'redirect_form_html': redirect_form_html,
                    'reference': result.get('reference'),
                    'amount': result.get('amount'),
                    'payment_reference': payment_reference,
                }

            redirect_url = result.get('redirect_url')
            if redirect_url:
                return {'redirect_url': redirect_url, 'payment_reference': payment_reference}

            logger.warning(f"[ODOO-API] Group pay: no redirect data in result keys={list(result.keys())}")
            return None

        except Exception as e:
            logger.error(f"[ODOO-API] Group pay failed: {e}")
            return None

    @staticmethod
    def _parse_date(date_val) -> Optional[date]:
        """Parse date from Odoo format."""
        if not date_val:
            return None
        if isinstance(date_val, date):
            return date_val
        if isinstance(date_val, str):
            try:
                return datetime.strptime(date_val, '%Y-%m-%d').date()
            except ValueError:
                return None
        return None

    def check_payment_status(self, odoo_ids: List[int]) -> Dict[int, str]:
        """
        Check payment_state for specific invoice IDs in Odoo.

        Uses payment_state as primary signal, with amount_residual as fallback
        (handles cases where PayZen IPN was processed but payment_state wasn't
        updated yet due to Odoo reconciliation delays).

        Also checks payment.transaction records as a final fallback — this catches
        cases where PayZen processed the payment but Odoo hasn't reconciled yet
        (reconciliation may be deferred to a cron job).

        Args:
            odoo_ids: List of Odoo invoice IDs to check

        Returns:
            Dict mapping odoo_id -> mapped status string
        """
        if not odoo_ids:
            return {}

        logger.info(f"[ODOO-API] Checking payment status for {len(odoo_ids)} invoices: {odoo_ids[:10]}{'...' if len(odoo_ids) > 10 else ''}")

        invoices = self._execute(
            'account.move',
            'search_read',
            [['id', 'in', odoo_ids]],
            fields=['id', 'name', 'payment_state', 'amount_residual', 'amount_total'],
        )

        logger.info(f"[ODOO-API] Odoo returned {len(invoices)} invoices")
        result = {}
        still_unpaid_ids = []
        still_unpaid_names = {}  # odoo_id -> invoice name (for fallback search)
        for inv in invoices:
            raw_state = inv.get('payment_state')
            mapped = self._map_payment_state(raw_state)

            # Fallback: if payment_state says not_paid but amount_residual is 0,
            # the invoice has been paid (reconciliation may lag behind)
            amount_residual = float(inv.get('amount_residual', -1))
            amount_total = float(inv.get('amount_total', 0))

            logger.info(f"[ODOO-API] Invoice {inv['id']} ({inv.get('name', '?')}): "
                        f"payment_state={raw_state!r}, amount_residual={amount_residual}, "
                        f"amount_total={amount_total} -> mapped={mapped!r}")

            if mapped == 'unpaid' and amount_total > 0 and abs(amount_residual) < 0.01:
                logger.info(f"[ODOO-API] Invoice {inv['id']}: amount_residual~0, overriding to 'paid'")
                mapped = 'paid'

            result[inv['id']] = mapped
            if mapped == 'unpaid':
                still_unpaid_ids.append(inv['id'])
                inv_name = inv.get('name')
                if inv_name:
                    still_unpaid_names[inv['id']] = inv_name
            else:
                logger.info(f"[ODOO-API] Invoice {inv['id']}: final status -> {mapped}")

        # Secondary check: for still-unpaid invoices, look for completed payment transactions
        # This catches cases where PayZen processed the payment but Odoo hasn't reconciled yet
        if still_unpaid_ids:
            paid_by_tx = set()

            # Method 1: Search by invoice_ids Many2many link
            try:
                transactions = self._execute(
                    'payment.transaction',
                    'search_read',
                    [
                        ['invoice_ids', 'in', still_unpaid_ids],
                        ['state', 'in', ['done', 'authorized']],
                    ],
                    fields=['invoice_ids', 'state', 'reference'],
                )
                logger.info(f"[ODOO-API] payment.transaction search by invoice_ids: found {len(transactions)} transaction(s)")
                for tx in transactions:
                    for inv_id in tx.get('invoice_ids', []):
                        if inv_id in still_unpaid_ids:
                            paid_by_tx.add(inv_id)
                            logger.info(f"[ODOO-API] Invoice {inv_id}: found completed transaction {tx.get('reference')!r} (state={tx['state']})")
            except Exception as e:
                logger.warning(f"[ODOO-API] payment.transaction search by invoice_ids failed: {e}")

            # Method 2: If Method 1 found nothing, try searching by reference pattern
            # In Odoo, transaction references often start with the invoice name (e.g. "INV/2024/0001-1")
            remaining_unpaid = [oid for oid in still_unpaid_ids if oid not in paid_by_tx]
            names_to_search = {oid: still_unpaid_names[oid] for oid in remaining_unpaid if oid in still_unpaid_names}
            if names_to_search:
                try:
                    # Build OR domain for reference matching, AND with state filter
                    name_list = list(names_to_search.values())
                    or_parts = []
                    if len(name_list) > 1:
                        or_parts = ['|'] * (len(name_list) - 1)
                    for name in name_list:
                        or_parts.append(['reference', 'like', name])
                    # Combine: (ref like A OR ref like B ...) AND state in [done, authorized]
                    ref_domain = or_parts + [['state', 'in', ['done', 'authorized']]]

                    ref_transactions = self._execute(
                        'payment.transaction',
                        'search_read',
                        ref_domain,
                        fields=['invoice_ids', 'state', 'reference', 'amount'],
                    )
                    logger.info(f"[ODOO-API] payment.transaction search by reference: found {len(ref_transactions)} transaction(s)")
                    for tx in ref_transactions:
                        ref = tx.get('reference', '')
                        # Match transaction to invoice by reference prefix
                        for oid, name in names_to_search.items():
                            if name in ref and oid not in paid_by_tx:
                                paid_by_tx.add(oid)
                                logger.info(f"[ODOO-API] Invoice {oid} ({name}): found transaction by reference {ref!r} (state={tx['state']})")
                except Exception as e:
                    logger.warning(f"[ODOO-API] payment.transaction search by reference failed: {e}")

            # Method 3: Check account.payment records linked to the invoices
            # In Odoo 17/18, a "group payment" from the account.payment.register wizard
            # still creates a single account.payment with reconciled_invoice_ids containing
            # all paid invoices — so this query handles native group payments transparently.
            remaining_unpaid = [oid for oid in still_unpaid_ids if oid not in paid_by_tx]
            if remaining_unpaid:
                try:
                    payments = self._execute(
                        'account.payment',
                        'search_read',
                        [
                            ['reconciled_invoice_ids', 'in', remaining_unpaid],
                            ['state', 'in', ['posted', 'sent', 'reconciled', 'paid', 'in_process']],
                        ],
                        fields=['reconciled_invoice_ids', 'state', 'amount'],
                    )
                    logger.info(f"[ODOO-API] account.payment search: found {len(payments)} payment(s)")
                    for pmt in payments:
                        for inv_id in pmt.get('reconciled_invoice_ids', []):
                            if inv_id in remaining_unpaid and inv_id not in paid_by_tx:
                                paid_by_tx.add(inv_id)
                                logger.info(f"[ODOO-API] Invoice {inv_id}: found posted payment (amount={pmt.get('amount')})")
                except Exception as e:
                    logger.warning(f"[ODOO-API] account.payment search failed: {e}")

            # Method 4: Check account.payment.group (OCA module / newer Odoo localizations)
            # Antelope's Odoo now uses group payments — a single account.payment.group
            # aggregates multiple account.payment lines and pays multiple invoices at once.
            # The group's matched_move_line_ids / to_pay_move_line_ids point to the
            # journal items being paid; their move_id is the invoice (account.move).
            remaining_unpaid = [oid for oid in still_unpaid_ids if oid not in paid_by_tx]
            if remaining_unpaid:
                try:
                    groups = self._execute(
                        'account.payment.group',
                        'search_read',
                        [
                            ['to_pay_move_line_ids.move_id', 'in', remaining_unpaid],
                            ['state', 'in', ['posted', 'confirmed', 'paid']],
                        ],
                        fields=['id', 'name', 'state', 'to_pay_move_line_ids', 'matched_move_line_ids'],
                    )
                    logger.info(f"[ODOO-API] account.payment.group search: found {len(groups)} group(s)")
                    line_ids = []
                    for grp in groups:
                        line_ids.extend(grp.get('matched_move_line_ids') or grp.get('to_pay_move_line_ids') or [])
                    if line_ids:
                        lines = self._execute(
                            'account.move.line',
                            'read',
                            list(set(line_ids)),
                            fields=['move_id'],
                        )
                        for line in lines:
                            move_id = line.get('move_id')
                            if isinstance(move_id, (list, tuple)) and move_id:
                                move_id = move_id[0]
                            if move_id in remaining_unpaid and move_id not in paid_by_tx:
                                paid_by_tx.add(move_id)
                                logger.info(f"[ODOO-API] Invoice {move_id}: found in confirmed payment group")
                except xmlrpc.client.Fault as e:
                    msg = str(e).lower()
                    if 'account.payment.group' in msg and ('does not exist' in msg or 'unknown' in msg or 'no such' in msg or 'invalidmodel' in msg):
                        logger.debug("[ODOO-API] account.payment.group not available in this Odoo instance, skipping")
                    else:
                        logger.warning(f"[ODOO-API] account.payment.group search failed: {e}")
                except Exception as e:
                    logger.warning(f"[ODOO-API] account.payment.group search failed: {e}")

            for inv_id in paid_by_tx:
                result[inv_id] = 'paid'

            if paid_by_tx:
                logger.info(f"[ODOO-API] Transaction/payment fallback resolved {len(paid_by_tx)} invoice(s) as paid")

        return result

    @staticmethod
    def _map_payment_state(state) -> str:
        """Map Odoo payment state to our status.

        Covers payment_state values across Odoo 14–18:
        - paid, in_payment, not_paid, partial, reversed (all versions)
        - invoicing_legacy (legacy data migrated from older Odoo)
        - blocked (Odoo 18: invoice manually marked as not collectable)
        """
        mapping = {
            'paid': 'paid',
            'in_payment': 'paid',      # Odoo portal treats in_payment as paid
            'not_paid': 'unpaid',
            'partial': 'partial',
            # An invoice fully offset by a credit note (avoir) — the customer
            # owes nothing and Odoo's portal shows it as "Payé". Treat it as
            # settled; its matching RDHL credit note is subtracted separately in
            # the accounting totals, so the pair nets to zero.
            'reversed': 'paid',
            'blocked': 'unpaid',       # Odoo 18: invoice flagged uncollectable
            'invoicing_legacy': 'unpaid',
        }
        result = mapping.get(state)
        if result is None:
            logger.warning(f"[ODOO-API] Unmapped payment_state: {state!r} — defaulting to 'unpaid'")
            return 'unpaid'
        return result

    def get_payment_transactions(self, invoice_id: int) -> List[Dict]:
        """
        Fetch payment transactions linked to an invoice from Odoo.

        Returns list of transaction dicts with provider_reference, amount, state, date.
        """
        try:
            # Find payment transactions linked to this invoice
            # In Odoo, payment.transaction has invoice_ids (many2many to account.move)
            transactions = self._execute(
                'payment.transaction',
                'search_read',
                [
                    ['invoice_ids', 'in', [invoice_id]],
                    ['state', 'in', ['done', 'authorized']],
                ],
                fields=[
                    'reference', 'provider_reference', 'amount',
                    'currency_id', 'state', 'date', 'provider_id',
                    'partner_name', 'partner_id',
                ],
            )

            logger.info(f"[ODOO-API] Found {len(transactions)} payment transactions for invoice {invoice_id}")
            return transactions
        except Exception as e:
            logger.warning(f"[ODOO-API] Could not fetch payment transactions for invoice {invoice_id}: {e}")
            return []

    def get_transaction_attachment(self, transaction_id: int) -> Optional[Dict]:
        """
        Try to find a PDF attachment linked to a payment transaction in Odoo.

        Searches ir.attachment for files linked to the payment.transaction record,
        or to the related account.payment / account.move.

        Returns dict with 'name', 'datas' (base64), 'mimetype' or None.
        """
        import base64

        try:
            # Search for attachments on the payment.transaction itself
            attachments = self._execute(
                'ir.attachment',
                'search_read',
                [
                    ['res_model', '=', 'payment.transaction'],
                    ['res_id', '=', transaction_id],
                    ['mimetype', 'like', 'pdf'],
                ],
                fields=['name', 'datas', 'mimetype'],
            )

            if attachments:
                logger.info(f"[ODOO-API] Found {len(attachments)} PDF attachment(s) on payment.transaction {transaction_id}")
                return attachments[0]

            # Try on account.payment linked to this transaction.
            # payment_group_id only exists if the account_payment_group module is installed,
            # so read it optionally and fall back to id-only on field-not-found errors.
            try:
                payments = self._execute(
                    'account.payment',
                    'search_read',
                    [['payment_transaction_id', '=', transaction_id]],
                    fields=['id', 'payment_group_id'],
                )
            except xmlrpc.client.Fault:
                payments = self._execute(
                    'account.payment',
                    'search_read',
                    [['payment_transaction_id', '=', transaction_id]],
                    fields=['id'],
                )
            payment_group_ids = set()
            for payment in payments:
                pay_attachments = self._execute(
                    'ir.attachment',
                    'search_read',
                    [
                        ['res_model', '=', 'account.payment'],
                        ['res_id', '=', payment['id']],
                        ['mimetype', 'like', 'pdf'],
                    ],
                    fields=['name', 'datas', 'mimetype'],
                )
                if pay_attachments:
                    logger.info(f"[ODOO-API] Found PDF attachment on account.payment {payment['id']}")
                    return pay_attachments[0]
                # Track parent payment group for group-payment receipts
                grp = payment.get('payment_group_id')
                if isinstance(grp, (list, tuple)) and grp:
                    payment_group_ids.add(grp[0])

            # Try on account.payment.group (group payments — receipt is often attached
            # to the parent group rather than the individual payment)
            for grp_id in payment_group_ids:
                try:
                    grp_attachments = self._execute(
                        'ir.attachment',
                        'search_read',
                        [
                            ['res_model', '=', 'account.payment.group'],
                            ['res_id', '=', grp_id],
                            ['mimetype', 'like', 'pdf'],
                        ],
                        fields=['name', 'datas', 'mimetype'],
                    )
                    if grp_attachments:
                        logger.info(f"[ODOO-API] Found PDF attachment on account.payment.group {grp_id}")
                        return grp_attachments[0]
                except Exception as e:
                    logger.debug(f"[ODOO-API] account.payment.group attachment lookup failed: {e}")

            # Try mail.message attachments on the transaction
            messages = self._execute(
                'mail.message',
                'search_read',
                [
                    ['model', '=', 'payment.transaction'],
                    ['res_id', '=', transaction_id],
                    ['attachment_ids', '!=', False],
                ],
                fields=['attachment_ids'],
            )
            for msg in messages:
                if msg.get('attachment_ids'):
                    msg_attachments = self._execute(
                        'ir.attachment',
                        'read',
                        msg['attachment_ids'],
                        fields=['name', 'datas', 'mimetype'],
                    )
                    for att in msg_attachments:
                        if att.get('mimetype') and 'pdf' in att['mimetype']:
                            logger.info(f"[ODOO-API] Found PDF in mail.message for transaction {transaction_id}")
                            return att

            logger.info(f"[ODOO-API] No PDF attachment found for transaction {transaction_id}")
            return None

        except Exception as e:
            logger.warning(f"[ODOO-API] Error searching attachments for transaction {transaction_id}: {e}")
            return None


class AsyncOdooAPIClient:
    """
    Async wrapper for OdooAPIClient.
    Runs sync operations in thread pool for non-blocking IO.
    """

    def __init__(self, *args, **kwargs):
        self._client = OdooAPIClient(*args, **kwargs)
        self._loop = None

    async def __aenter__(self):
        self._loop = asyncio.get_event_loop()
        await self._loop.run_in_executor(None, self._client.authenticate)
        return self

    async def __aexit__(self, *args):
        pass

    async def get_invoices(self, *args, **kwargs) -> List[Dict[str, Any]]:
        return await self._loop.run_in_executor(
            None,
            lambda: self._client.get_invoices(*args, **kwargs)
        )

    async def get_invoice_attachments(self, invoice_id: int) -> List[Dict[str, Any]]:
        return await self._loop.run_in_executor(
            None,
            lambda: self._client.get_invoice_attachments(invoice_id)
        )

    async def download_invoice_pdf(self, *args, **kwargs) -> Optional[str]:
        return await self._loop.run_in_executor(
            None,
            lambda: self._client.download_invoice_pdf(*args, **kwargs)
        )

    async def render_portal_invoice_pdf(self, *args, **kwargs) -> Optional[str]:
        return await self._loop.run_in_executor(
            None,
            lambda: self._client.render_portal_invoice_pdf(*args, **kwargs)
        )

    async def get_overdue_payment_link(self, *args, **kwargs) -> Optional[Dict[str, Any]]:
        return await self._loop.run_in_executor(
            None,
            lambda: self._client.get_overdue_payment_link(*args, **kwargs)
        )

    async def download_all_attachments(self, *args, **kwargs) -> Dict[str, str]:
        return await self._loop.run_in_executor(
            None,
            lambda: self._client.download_all_attachments(*args, **kwargs)
        )

    async def download_attachment(self, attachment_id: int) -> Optional[bytes]:
        return await self._loop.run_in_executor(
            None,
            lambda: self._client.download_attachment(attachment_id)
        )

    async def check_payment_status(self, odoo_ids: List[int]) -> Dict[int, str]:
        return await self._loop.run_in_executor(
            None,
            lambda: self._client.check_payment_status(odoo_ids)
        )

    async def lookup_invoices_by_name(self, invoice_numbers: List[str]) -> Dict[str, Dict]:
        return await self._loop.run_in_executor(
            None,
            lambda: self._client.lookup_invoices_by_name(invoice_numbers)
        )
