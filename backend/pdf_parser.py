"""PDF parsing utilities for extracting AWB data from DHL documents."""
import re
import logging
from datetime import datetime
from pathlib import Path
from typing import Optional
import pdfplumber
import fitz  # PyMuPDF - better for column-based layouts

# Setup logger
logger = logging.getLogger("pdf-parser")

# ============== AMOUNT LIMITS ==============
# These limits help filter out incorrect values (e.g., parsing errors, AWB numbers as amounts)
# Increase if legitimate invoices exceed these thresholds
MAX_FDDQ_AMOUNT = 50000  # FDDQ invoices rarely exceed 50k€
MAX_FDDQ_AMOUNT_FALLBACK = 10000  # More conservative limit for fallback strategy
MAX_FRET_AMOUNT = 500000  # FRET invoices rarely exceed 500k€

# ============== WEIGHT CONVERSION ==============
# DHL PDF documents contain weights in LBS (pounds)
LBS_TO_KG = 0.453592  # 1 pound = 0.453592 kilograms


def lbs_to_kg(weight_lbs: float) -> float:
    """Convert weight from pounds (LBS) to kilograms (KG)."""
    if weight_lbs is None:
        return None
    return round(weight_lbs * LBS_TO_KG, 2)

# Country name to ISO code mapping for destination codes
COUNTRY_TO_CODE = {
    # English names
    "united states of america": "US",
    "united states": "US",
    "usa": "US",
    "u.s.a.": "US",
    "france": "FR",
    "french republic": "FR",
    "guadeloupe": "GP",
    "martinique": "MQ",
    "french guiana": "GF",
    "guyane": "GF",
    "reunion": "RE",
    "réunion": "RE",
    "saint martin": "MF",
    "st. martin": "MF",
    "sint maarten": "SX",
    "st. maarten": "SX",
    "saint barthelemy": "BL",
    "st. barthelemy": "BL",
    "saint barthélemy": "BL",
    "united kingdom": "GB",
    "great britain": "GB",
    "england": "GB",
    "germany": "DE",
    "deutschland": "DE",
    "italy": "IT",
    "italia": "IT",
    "spain": "ES",
    "españa": "ES",
    "canada": "CA",
    "mexico": "MX",
    "brasil": "BR",
    "brazil": "BR",
    "netherlands": "NL",
    "belgium": "BE",
    "switzerland": "CH",
    "austria": "AT",
    "portugal": "PT",
    "australia": "AU",
    "new zealand": "NZ",
    "japan": "JP",
    "china": "CN",
    "hong kong": "HK",
    "singapore": "SG",
    "south korea": "KR",
    "india": "IN",
    "russia": "RU",
    "poland": "PL",
    "sweden": "SE",
    "norway": "NO",
    "denmark": "DK",
    "finland": "FI",
    "ireland": "IE",
    "greece": "GR",
    "czech republic": "CZ",
    "hungary": "HU",
    "romania": "RO",
    "bulgaria": "BG",
    "croatia": "HR",
    "slovenia": "SI",
    "slovakia": "SK",
    "luxembourg": "LU",
    "monaco": "MC",
    "israel": "IL",
    "united arab emirates": "AE",
    "uae": "AE",
    "dubai": "AE",
    "saudi arabia": "SA",
    "qatar": "QA",
    "bahrain": "BH",
    "kuwait": "KW",
    "oman": "OM",
    "turkey": "TR",
    "south africa": "ZA",
    "egypt": "EG",
    "morocco": "MA",
    "tunisia": "TN",
    "argentina": "AR",
    "chile": "CL",
    "colombia": "CO",
    "peru": "PE",
    "venezuela": "VE",
    "puerto rico": "PR",
    "dominican republic": "DO",
    "jamaica": "JM",
    "bahamas": "BS",
    "barbados": "BB",
    "trinidad and tobago": "TT",
    "costa rica": "CR",
    "panama": "PA",
    "anguilla": "AI",
    "antigua and barbuda": "AG",
    "aruba": "AW",
    "bermuda": "BM",
    "british virgin islands": "VG",
    "cayman islands": "KY",
    "curacao": "CW",
    "curaçao": "CW",
    "dominica": "DM",
    "grenada": "GD",
    "haiti": "HT",
    "montserrat": "MS",
    "netherlands antilles": "AN",
    "saint kitts and nevis": "KN",
    "saint lucia": "LC",
    "saint vincent and the grenadines": "VC",
    "turks and caicos islands": "TC",
    "us virgin islands": "VI",
}


def get_country_code(country_name: str) -> str:
    """Convert country name to ISO 2-letter code."""
    if not country_name:
        return None
    normalized = country_name.lower().strip()
    # Direct lookup
    if normalized in COUNTRY_TO_CODE:
        return COUNTRY_TO_CODE[normalized]
    # Check if any key is contained in the name
    for name, code in COUNTRY_TO_CODE.items():
        if name in normalized:
            return code
    return None


# Pre-compiled regex patterns for better performance (compiled once at module load)
# FDDQ patterns
RE_FDDQ_INVOICE = re.compile(r"(FDDQ\d{2}-\d+)")
RE_FDDQ_AWB = re.compile(r"AWB[:\s]*[\n\s]*(\d{10})", re.IGNORECASE)
RE_FDDQ_DDQ_REF = re.compile(r"(DDQ\d{6}-\d+)")
RE_FDDQ_TOTAL_TTC = re.compile(r"Total\s+TTC\s*[:\s]*([\d\s]+[,.][\d]{2})\s*€?", re.IGNORECASE)
RE_FDDQ_A_PAYER = re.compile(r"(?:NET\s+)?[AÀ]\s*PAYER\s*[:\s]*([\d\s]+[,.][\d]{2})\s*€?", re.IGNORECASE)
RE_FDDQ_TOTAL = re.compile(r"(?:^|\n)\s*Total\s+([\d\s]+[,.][\d]{2})\s*€?", re.IGNORECASE)
RE_FDDQ_CUSTOMS = re.compile(r"[Vv]aleur\s+en\s+douane[:\s]*([\d\s,]+)")
RE_FDDQ_DATE = re.compile(r"[Dd]ate\s+(?:de\s+)?facture[:\s]*(\d{2}/\d{2}/\d{4})")

# OB patterns
RE_OB_SEQUENCE = re.compile(r"SEQUENCE\s*NO[.:]?\s*([A-Z]{4,5}\d+)", re.IGNORECASE)
RE_OB_ACCOUNT = re.compile(r"ACCOUNT\s*NO[.:]?\s*(\d+)", re.IGNORECASE)
RE_OB_INV_DATE = re.compile(r"INVOICE\s*DATE[.:]?\s*(\d{2}/\d{2}/\d{4})", re.IGNORECASE)
RE_OB_DUE_DATE = re.compile(r"DUE\s*DATE[.:]?\s*(\d{2}/\d{2}/\d{4})", re.IGNORECASE)
RE_OB_TOTAL_USD = re.compile(r"TOTAL\s+USD\s+([\d,]+\.?\d*)", re.IGNORECASE)

# Antelope patterns - DHL invoices and RDHL credit notes (avoirs)
RE_ANTELOPE_INV = re.compile(r"((?:R?DHL)\d{2}-\d{2}-\d+)")  # Matches DHL25-12-202 and RDHL25-12-202
RE_ANTELOPE_SEQUENCE = re.compile(r"[Nn]um[eé]ro\s+de\s+s[eé]quence\s+DHL\s*[:\s]+([A-Z]{4,5}\d+)")
RE_ANTELOPE_DATE = re.compile(r"[Dd]ate\s+de\s+la\s+facture\s*[:\s]+(\d{2}/\d{2}/\d{4})")
RE_ANTELOPE_DUE = re.compile(r"[Dd]ate\s+d['\u2019]?[eé]ch[eé]ance\s*[:\s]+(\d{2}/\d{2}/\d{4})")
RE_ANTELOPE_RATE = re.compile(r"[Tt]aux\s+EUR/USD\s+(?:de\s+)?(\d+[,\.]\d+)")
# Strict amount pattern: 1-3 digits, optional thousands groups (space-separated), decimal, 2 cents
# This avoids capturing "2026 251,05" as a single number
# (?<!\d) = negative lookbehind ensures we don't start from middle of a year like "2025"
# Handles various Unicode spaces: regular space, non-breaking space (\xa0), narrow no-break space (\u202f)
RE_ANTELOPE_TOTAL = re.compile(r"[Tt]otal\s+((?<!\d)\d{1,3}(?:[\s\xa0\u202f]\d{3})*[,\.]\d{2})\s*€")

# General patterns
RE_10_DIGIT = re.compile(r"\b(\d{10})\b")
RE_AMOUNT_EUR = re.compile(r"([\d\s]+[,.][\d]{2})\s*€")

# Pattern to detect doubled characters (e.g., "EExxppééddiitteeuurr" -> "Expéditeur")
RE_DOUBLED_CHARS = re.compile(r'(.)\1')


def _fix_doubled_text(text: str) -> str:
    """
    Fix text where characters are doubled due to PDF font rendering issues.

    Some PDFs render bold/special text by duplicating each character:
    "EExxppééddiitteeuurr::" -> "Expéditeur:"

    Strategy: Fix individual lines that look doubled, even if not all lines are affected.
    """
    # Pattern to detect lines that are fully doubled (3+ consecutive pairs)
    doubled_pattern = re.compile(r'((.)\2){3,}')  # 3+ consecutive doubled chars

    if not doubled_pattern.search(text):
        return text  # Text is normal, return as-is

    logger.info("[PDF] Detected doubled-character text, attempting to fix...")

    lines = text.split('\n')
    fixed_lines = []
    fixed_count = 0

    for line in lines:
        if not line.strip():
            fixed_lines.append(line)
            continue

        # Check if this line has doubled pattern
        if doubled_pattern.search(line):
            # Count consecutive doubled pairs
            pairs = RE_DOUBLED_CHARS.findall(line)
            line_len = len(line.replace(' ', ''))  # Ignore spaces in count

            # If >50% of non-space chars are part of doubled pairs, dedupe
            if line_len > 0 and len(pairs) * 2 > line_len * 0.5:
                fixed_line = RE_DOUBLED_CHARS.sub(r'\1', line)
                fixed_lines.append(fixed_line)
                fixed_count += 1
                logger.debug(f"[PDF] Fixed doubled line: '{line[:30]}...' -> '{fixed_line[:30]}...'")
            else:
                fixed_lines.append(line)
        else:
            fixed_lines.append(line)

    if fixed_count > 0:
        logger.info(f"[PDF] Fixed {fixed_count} doubled-text lines")

    return '\n'.join(fixed_lines)


def _parse_amount(raw_value: str) -> Optional[float]:
    """Parse a currency amount string in FR/US formats into float."""
    if not raw_value:
        return None
    value = raw_value.strip()
    value = re.sub(r"[^\d,.\-]", "", value)
    if not value:
        return None

    if "," in value and "." in value:
        if value.rfind(",") > value.rfind("."):
            value = value.replace(".", "").replace(",", ".")
        else:
            value = value.replace(",", "")
    else:
        value = value.replace(",", ".")

    try:
        return float(value)
    except ValueError:
        return None


def _extract_last_eur_amount(
    text: str,
    excluded_keywords: Optional[list[str]] = None,
    max_amount: float = MAX_FRET_AMOUNT
) -> Optional[float]:
    """Extract the last EUR amount from text, skipping excluded keywords.

    Uses strict pattern to avoid capturing year+amount (e.g., "2026 251,05").
    Applies sanity check to reject unreasonably large amounts.
    """
    excluded_keywords = excluded_keywords or []
    candidates = []

    # Use strict pattern: 1-3 digits, optional space+3digit groups, decimal
    # (?<!\d) = negative lookbehind ensures we don't start from middle of a year like "2025"
    # Handles various Unicode spaces: regular space, non-breaking space (\xa0), narrow no-break space (\u202f)
    strict_eur_pattern = re.compile(r"((?<!\d)\d{1,3}(?:[\s\xa0\u202f]\d{3})*[,\.]\d{2})\s*€")

    for line in text.splitlines():
        line_lower = line.lower()
        if any(keyword in line_lower for keyword in excluded_keywords):
            continue
        match = strict_eur_pattern.search(line)
        if match:
            amount = _parse_amount(match.group(1))
            # Apply sanity check - reject unreasonably large amounts
            if amount is not None and 0 < amount < max_amount:
                candidates.append(amount)
    return candidates[-1] if candidates else None


def _merge_subtotal_lines(lines: list[str]) -> list[str]:
    """Merge wrapped Sub Total lines so AWB and amounts stay on the same line."""
    merged_lines = []
    skip_next = False
    for index, line in enumerate(lines):
        if skip_next:
            skip_next = False
            continue
        if re.search(r"\bSub\s+Total\b", line, re.IGNORECASE) and not RE_10_DIGIT.search(line):
            if index + 1 < len(lines):
                merged_lines.append(f"{line} {lines[index + 1]}")
                skip_next = True
                continue
        merged_lines.append(line)
    return merged_lines


class PdfParser:
    """Parser for DHL invoice and shipment documents."""

    @staticmethod
    def parse_fddq(pdf_path: str) -> dict:
        """
        Parse a FDDQ (Droit de Quai) invoice PDF.

        Extracts:
        - Invoice number (FDDQ26-xxxxx)
        - AWB number (10 digits) - key for matching
        - DDQ reference
        - Total amount
        - Customs value
        - Shipper info

        Args:
            pdf_path: Path to the FDDQ PDF file

        Returns:
            Dictionary with extracted data
        """
        result = {
            "invoice_number": None,
            "awb_number": None,
            "ddq_reference": None,
            "total_amount": None,
            "customs_value": None,
            "shipper_name": None,
            "shipper_address": None,
            "consignee_name": None,
            "consignee_address": None,
            "invoice_date": None,
        }

        try:
            logger.info(f"[FDDQ] Parsing: {pdf_path}")
            with pdfplumber.open(pdf_path) as pdf:
                if not pdf.pages:
                    logger.warning(f"[FDDQ] No pages in PDF: {pdf_path}")
                    return result

                text = pdf.pages[0].extract_text() or ""

                # Fix doubled characters from PDF rendering issues (e.g., "EExxppééddiitteeuurr" -> "Expéditeur")
                text = _fix_doubled_text(text)
                logger.debug(f"[FDDQ] Extracted text ({len(text)} chars): {text[:500]}...")

                # Extract invoice number (FDDQ26-00753)
                invoice_match = RE_FDDQ_INVOICE.search(text)
                if invoice_match:
                    result["invoice_number"] = invoice_match.group(1)
                    logger.info(f"[FDDQ] Found invoice: {result['invoice_number']}")

                # Extract AWB number - try multiple patterns
                # Pattern 1: AWB: followed by 10 digits (with possible newline/spaces)
                awb_match = RE_FDDQ_AWB.search(text)
                if awb_match:
                    result["awb_number"] = awb_match.group(1)
                    logger.info(f"[FDDQ] Found AWB (pattern 1): {result['awb_number']}")
                else:
                    # Pattern 2: Look for 10-digit number near DDQ reference
                    ddq_area = re.search(r"DDQ\d{6}-\d+[\s\n]*(\d{10})", text)
                    if ddq_area:
                        result["awb_number"] = ddq_area.group(1)
                        logger.info(f"[FDDQ] Found AWB (pattern 2): {result['awb_number']}")
                    else:
                        # Pattern 3: Find all 10-digit numbers
                        all_10digit = re.findall(r"\b(\d{10})\b", text)
                        logger.debug(f"[FDDQ] All 10-digit numbers: {all_10digit}")
                        for num in all_10digit:
                            if num[0] not in ('0', '1'):
                                result["awb_number"] = num
                                logger.info(f"[FDDQ] Found AWB (pattern 3): {result['awb_number']}")
                                break

                # Extract DDQ reference (DDQ202601-01594)
                ddq_match = RE_FDDQ_DDQ_REF.search(text)
                if ddq_match:
                    result["ddq_reference"] = ddq_match.group(1)
                    logger.debug(f"[FDDQ] Found DDQ ref: {result['ddq_reference']}")

                # Extract the invoice total from the yellow box
                amount_found = False

                # Strategy 1: Look for explicit total labels
                explicit_total_patterns = [
                    (r"(?:NET\s+)?[AÀ]\s*PAYER\s*[:\s]*([\d\s]+[,.][\d]{2})\s*€?", "A PAYER"),
                    (r"Total\s+TTC\s*[:\s]*([\d\s]+[,.][\d]{2})\s*€?", "Total TTC"),
                    (r"Montant\s+total\s*[:\s]*([\d\s]+[,.][\d]{2})\s*€?", "Montant total"),
                    (r"TOTAL\s+FACTURE\s*[:\s]*([\d\s]+[,.][\d]{2})\s*€?", "TOTAL FACTURE"),
                ]

                for pattern, label in explicit_total_patterns:
                    match = re.search(pattern, text, re.IGNORECASE)
                    if match:
                        amount = _parse_amount(match.group(1))
                        if amount is not None:
                            logger.debug(f"[FDDQ] Found '{label}' match: {amount}")
                            # Accept 0.00 for non-taxable invoices, max 10000
                            if 0 <= amount < MAX_FDDQ_AMOUNT:
                                result["total_amount"] = amount
                                amount_found = True
                                logger.info(f"[FDDQ] Strategy 1 ({label}): {amount}€")
                                break

                # Strategy 2: Look for the LAST "Total" line with € symbol
                if not amount_found:
                    total_lines = RE_FDDQ_TOTAL.findall(text)
                    logger.debug(f"[FDDQ] Strategy 2 - All 'Total...€' matches: {total_lines}")
                    if total_lines:
                        amount = _parse_amount(total_lines[-1])
                        if amount is not None and 0 <= amount < MAX_FDDQ_AMOUNT:
                            result["total_amount"] = amount
                            amount_found = True
                            logger.info(f"[FDDQ] Strategy 2 (last Total): {amount}€")

                # Strategy 3: Table extraction
                if not amount_found:
                    try:
                        tables = pdf.pages[0].extract_tables()
                        logger.debug(f"[FDDQ] Strategy 3 - Found {len(tables)} tables")
                        candidate_amounts = []

                        for ti, table in enumerate(tables):
                            for ri, row in enumerate(table):
                                if not row:
                                    continue
                                row_text = ' '.join([str(cell) if cell else '' for cell in row]).lower()

                                # Skip customs value rows and payment status rows
                                if 'douane' in row_text or 'déclaré' in row_text or 'declare' in row_text:
                                    logger.debug(f"[FDDQ] Skipping customs row: {row_text[:50]}")
                                    continue
                                if 'montant d' in row_text or 'payé' in row_text or 'paye' in row_text:
                                    logger.debug(f"[FDDQ] Skipping payment status row: {row_text[:50]}")
                                    continue

                                # Look for "Total" row
                                if 'total' in row_text:
                                    logger.debug(f"[FDDQ] Found Total row (table {ti}, row {ri}): {row}")
                                    for cell in reversed(row):
                                        if cell:
                                            cell_str = str(cell).strip()
                                            amount_match = re.search(r'([\d\s]+[,.][\d]{2})', cell_str)
                                            if amount_match:
                                                amt = _parse_amount(amount_match.group(1))
                                                if amt is not None and 0 <= amt < MAX_FDDQ_AMOUNT:
                                                    candidate_amounts.append(amt)
                                                    logger.debug(f"[FDDQ] Table candidate: {amt}€")
                                                    break

                        if candidate_amounts:
                            result["total_amount"] = candidate_amounts[-1]
                            amount_found = True
                            logger.info(f"[FDDQ] Strategy 3 (table): {result['total_amount']}€")

                    except Exception as e:
                        logger.error(f"[FDDQ] Table extraction failed: {e}")

                # Strategy 4: Look for the last € amount on the page
                if not amount_found:
                    fallback_amount = _extract_last_eur_amount(
                        text,
                        excluded_keywords=["douane", "déclar", "declared", "valeur", "montant dû", "montant du", "payé"]
                    )
                    if fallback_amount is not None and fallback_amount < MAX_FDDQ_AMOUNT_FALLBACK:
                        result["total_amount"] = fallback_amount
                        logger.info(f"[FDDQ] Strategy 4 (last €): {fallback_amount}€")

                if result["total_amount"] is None:
                    logger.warning(f"[FDDQ] Could not extract amount from {pdf_path}")

                # Extract customs value (Valeur en douane)
                customs_match = RE_FDDQ_CUSTOMS.search(text)
                if customs_match:
                    result["customs_value"] = _parse_amount(customs_match.group(1))

                # Extract shipper info - multi-line address after "Expéditeur:" or "EXPEDITEUR"
                # Format on FDDQ invoices varies:
                # Pattern 1: "Expéditeur:" followed by address on next lines
                # Pattern 2: "EXPEDITEUR" in header, address in same column below
                # The block ends at: empty line, Destinataire, Facture, DDQ:, Date, AWB, or next section
                shipper_block_match = re.search(
                    r"(?:EXP[EÉ]DITEUR|Exp[eé]diteur)[:\s]*\n?(.+?)(?=\n\s*\n|\n\s*(?:DESTINATAIRE|Destinataire)|\n\s*Facture|\n\s*DDQ:|\n\s*Date|\n\s*AWB|$)",
                    text,
                    re.DOTALL | re.IGNORECASE
                )
                if shipper_block_match:
                    shipper_lines = shipper_block_match.group(1).strip().split('\n')
                    # Filter empty lines, dashes only, and lines that look like they belong to next section
                    shipper_lines = [
                        line.strip() for line in shipper_lines
                        if line.strip()
                        and line.strip() not in ['-', '--', '---']
                        and not re.match(r'^(Destinataire|DESTINATAIRE|Facture|DDQ|Date|AWB|Vers|De)', line.strip(), re.IGNORECASE)
                    ]
                    if shipper_lines:
                        result["shipper_name"] = shipper_lines[0]
                        if len(shipper_lines) > 1:
                            # Join all address lines with " | " separator
                            result["shipper_address"] = " | ".join(shipper_lines[1:])
                        else:
                            # If only one line, it might contain both name and address
                            result["shipper_address"] = None
                        logger.info(f"[FDDQ] Shipper: {result['shipper_name']}, Address: {result['shipper_address']}")
                else:
                    logger.warning(f"[FDDQ] No shipper block found in text")

                # Extract consignee (destinataire) - the block at top-right before "Expéditeur"
                # Format:
                # SAS SEAM - LAURENT EFFEL
                # Rue du General de Gaulle
                # Saint Barthélémy Gustavia 97133
                # Saint Barthélémy
                # This block appears before "Expéditeur:" in the text
                consignee_match = re.search(
                    r"(?:Saint-Barthélemy|97133\s+Saint-Barth[eé]lemy)\n\n(.+?)\n[Ee]xp[eé]diteur",
                    text,
                    re.DOTALL
                )
                if consignee_match:
                    consignee_lines = consignee_match.group(1).strip().split('\n')
                    consignee_lines = [line.strip() for line in consignee_lines if line.strip()]
                    if consignee_lines:
                        result["consignee_name"] = consignee_lines[0]
                        if len(consignee_lines) > 1:
                            result["consignee_address"] = " | ".join(consignee_lines[1:])
                        logger.debug(f"[FDDQ] Consignee: {result['consignee_name']}, Address: {result['consignee_address']}")

                # Extract invoice date
                date_match = RE_FDDQ_DATE.search(text)
                if date_match:
                    try:
                        result["invoice_date"] = datetime.strptime(
                            date_match.group(1), "%d/%m/%Y"
                        )
                    except ValueError:
                        pass

        except Exception as e:
            print(f"Error parsing FDDQ PDF {pdf_path}: {e}")

        return result

    @staticmethod
    def parse_ob_ib(pdf_path: str) -> dict:
        """
        Parse an OB_ or IB_ shipment document PDF.

        Extracts:
        - sequence_number: SBHR... sequence to match with Antelope invoices
        - account_number: DHL account number
        - invoice_date: Date of the OB
        - due_date: Payment due date
        - total_usd: Grand total in USD
        - awb_entries: List of AWB entry dictionaries with:
            - awb_number: 10-digit AWB
            - origin: 3-letter origin code
            - destination: 3-letter destination code
            - pieces: Number of pieces
            - weight: Weight in kg/lb
            - total_amount: Per-AWB subtotal in USD (from Sub Total line)
            - shipper_name, shipper_address: Shipper info (from SHPR:)
            - consignee_name, consignee_address: Consignee info (from CNEE:)
        """
        result = {
            "sequence_number": None,
            "account_number": None,
            "invoice_date": None,
            "due_date": None,
            "total_usd": None,
            "awb_entries": [],
        }

        try:
            logger.info(f"[OB] Parsing: {pdf_path}")

            # Use PyMuPDF (fitz) for text extraction - better for column-based layouts
            # This preserves the spatial structure of SHPR/CNEE columns
            full_text = ""
            try:
                doc = fitz.open(pdf_path)
                for page in doc:
                    full_text += page.get_text() + "\n"
                doc.close()
            except Exception as e:
                logger.warning(f"[OB] PyMuPDF failed, falling back to pdfplumber: {e}")
                with pdfplumber.open(pdf_path) as pdf:
                    for page in pdf.pages:
                        full_text += (page.extract_text() or "") + "\n"

            logger.debug(f"[OB] Full text:\n{full_text[:2000]}")

            # ============ HEADER INFO ============
            # SEQUENCE NO: SBHR000009080 or SBHIR00010130 (4-5 letters + digits)
            seq_match = RE_OB_SEQUENCE.search(full_text)
            if seq_match:
                result["sequence_number"] = seq_match.group(1)
                logger.info(f"[OB] Sequence: {result['sequence_number']}")

            # ACCOUNT NO.: 733827170
            acc_match = RE_OB_ACCOUNT.search(full_text)
            if acc_match:
                result["account_number"] = acc_match.group(1)
                logger.info(f"[OB] Account: {result['account_number']}")

            # INVOICE DATE: 29/12/2025
            inv_date_match = RE_OB_INV_DATE.search(full_text)
            if inv_date_match:
                try:
                    result["invoice_date"] = datetime.strptime(inv_date_match.group(1), "%d/%m/%Y")
                    logger.info(f"[OB] Invoice date: {result['invoice_date']}")
                except ValueError:
                    pass

            # DUE DATE: 13/01/2026
            due_date_match = RE_OB_DUE_DATE.search(full_text)
            if due_date_match:
                try:
                    result["due_date"] = datetime.strptime(due_date_match.group(1), "%d/%m/%Y")
                    logger.info(f"[OB] Due date: {result['due_date']}")
                except ValueError:
                    pass

            # TOTAL USD 419.43
            total_match = RE_OB_TOTAL_USD.search(full_text)
            if total_match:
                total_usd = _parse_amount(total_match.group(1))
                if total_usd is not None:
                    result["total_usd"] = total_usd
                logger.info(f"[OB] Total USD: {result['total_usd']}")

            # ============ AWB ENTRIES ============
            # Step 1: Find all Sub Total lines to get AWB numbers and their subtotals
            # Format varies:
            #   With discount: "Sub Total * 2566927860 1 11.00 295.48 -147.69 147.79"
            #   No discount:   "Sub Total * 6181927054 20 697.00 2718.05 2718.05"
            # Strategy: Find AWB number, then take the LAST number on the line as subtotal

            awb_data_map = {}  # AWB -> entry dict

            # Find all Sub Total lines
            merged_lines = _merge_subtotal_lines(full_text.split('\n'))
            for line in merged_lines:
                if 'Sub Total' in line or 'Sub  Total' in line:
                    # Extract AWB number (10 digits after *)
                    awb_match = re.search(r'\*?\s*(\d{10})', line)
                    if not awb_match:
                        continue
                    awb = awb_match.group(1)

                    # Extract all numbers from the line
                    numbers = re.findall(r'(-?[\d,]+\.\d+|-?[\d,]+|\d+)', line)
                    # Filter to get numeric values (exclude AWB which is 10 digits)
                    numeric_values = []
                    for n in numbers:
                        n_clean = n.replace(',', '')
                        if len(n_clean.replace('.', '').replace('-', '')) < 10:  # Not an AWB
                            parsed = _parse_amount(n_clean)
                            if parsed is not None:
                                numeric_values.append(parsed)

                    # Last number is the subtotal
                    if numeric_values:
                        subtotal = numeric_values[-1]
                        pieces = int(numeric_values[0]) if len(numeric_values) > 1 else None
                        weight_lbs = numeric_values[1] if len(numeric_values) > 2 else None
                        weight_kg = lbs_to_kg(weight_lbs) if weight_lbs else None
                        charges = numeric_values[2] if len(numeric_values) > 3 else None
                        # Discount is optional - present if we have 5+ numbers
                        discount = numeric_values[3] if len(numeric_values) > 4 else 0.0

                        logger.info(f"[OB] Sub Total AWB {awb}: pieces={pieces}, weight_lbs={weight_lbs}, weight_kg={weight_kg}, charges={charges}, discount={discount}, subtotal={subtotal} USD")

                        awb_data_map[awb] = {
                            "awb_number": awb,
                            "pieces": pieces,
                            "weight": weight_kg,
                            "weight_lbs": weight_lbs,
                            "charges_usd": charges,
                            "discount_usd": discount,
                            "total_amount": subtotal,
                            "origin": None,
                            "destination": None,
                            "product_code": None,
                            "service_type": None,
                            "shipper_name": None,
                            "shipper_address": None,
                            "consignee_name": None,
                            "consignee_address": None,
                        }

            # Step 2: Find AWB data lines (DATE ORIG AWB DEST ...)
            # Format: "19/12 SBH 2566927860 ZYP 1 11.00 B 208.95"
            awb_line_pattern = re.compile(
                r"(\d{2}/\d{2})\s+"    # Date (DD/MM)
                r"([A-Z]{3})\s+"        # Origin (3 letters)
                r"(\d{10})\s+"          # AWB number (10 digits)
                r"([A-Z]{3})\s+"        # Destination (3 letters)
                r"(\d+)\s+"             # Pieces
                r"([\d,.]+)\s+"         # Weight
                r"([A-Z])"              # Product code (P, D, X, B, etc.)
            )

            for match in awb_line_pattern.finditer(full_text):
                awb = match.group(3)
                origin = match.group(2)
                destination = match.group(4)
                product_code = match.group(7)

                if awb in awb_data_map:
                    awb_data_map[awb]["origin"] = origin
                    awb_data_map[awb]["destination"] = destination
                    awb_data_map[awb]["product_code"] = product_code
                    logger.debug(f"[OB] AWB {awb}: origin={origin}, dest={destination}, product={product_code}")
                else:
                    # AWB found in data line but not in Sub Total - create entry
                    weight_lbs = _parse_amount(match.group(6))
                    awb_data_map[awb] = {
                        "awb_number": awb,
                        "pieces": int(match.group(5)),
                        "weight": lbs_to_kg(weight_lbs),
                        "weight_lbs": weight_lbs,
                        "origin": origin,
                        "destination": destination,
                        "product_code": product_code,
                        "total_amount": None,
                        "service_type": None,
                        "shipper_name": None,
                        "shipper_address": None,
                        "consignee_name": None,
                        "consignee_address": None,
                    }
                    logger.debug(f"[OB] AWB {awb} from data line (no Sub Total found)")

            # Step 3: Extract SHPR: and CNEE: blocks for each AWB
            # Structure: SHPR: and CNEE: are in parallel columns
            # SHPR:     NAME1                    CNEE:     NAME2
            #           ADDRESS1                           ADDRESS2
            #           CITY1                              CITY2
            # Sub Total ...

            lines = full_text.split('\n')
            current_awb = None
            collecting_addresses = False
            cnee_column_pos = None  # Position where CNEE column starts
            shipper_lines = []
            consignee_lines = []

            def save_awb_addresses(awb, shpr_lines, cnee_lines):
                """Save collected address lines to the AWB entry."""
                if awb and awb in awb_data_map:
                    # Filter out empty lines
                    shpr_lines = [l for l in shpr_lines if l.strip()]
                    cnee_lines = [l for l in cnee_lines if l.strip()]

                    if shpr_lines:
                        awb_data_map[awb]["shipper_name"] = shpr_lines[0]
                        awb_data_map[awb]["shipper_address"] = " | ".join(shpr_lines[1:]) if len(shpr_lines) > 1 else None
                    if cnee_lines:
                        awb_data_map[awb]["consignee_name"] = cnee_lines[0]
                        awb_data_map[awb]["consignee_address"] = " | ".join(cnee_lines[1:]) if len(cnee_lines) > 1 else None

                    logger.debug(f"[OB] AWB {awb} addresses: SHPR={shpr_lines}, CNEE={cnee_lines}")

            for line in lines:
                # Check if this line contains an AWB number (start of new AWB block)
                # Format: "19/12  OPO  4724997476  SBH ..."
                awb_in_line = re.search(r"^\s*\d{2}/\d{2}\s+[A-Z]{3}\s+(\d{10})", line)
                if awb_in_line:
                    # Save previous AWB's data
                    save_awb_addresses(current_awb, shipper_lines, consignee_lines)

                    current_awb = awb_in_line.group(1)
                    shipper_lines = []
                    consignee_lines = []
                    collecting_addresses = False
                    cnee_column_pos = None
                    continue

                # Stop collecting at Sub Total (end of AWB block)
                if 'Sub Total' in line or 'Sub  Total' in line:
                    save_awb_addresses(current_awb, shipper_lines, consignee_lines)
                    shipper_lines = []
                    consignee_lines = []
                    collecting_addresses = False
                    cnee_column_pos = None
                    continue

                # Check for SHPR: and CNEE: line (start of address block)
                # Format: "SHPR:     LIDIA NEVES                    CNEE:     ANNIE EFFEL"
                shpr_cnee_match = re.search(r"SHPR[:\s]+(.+?)\s{4,}CNEE[:\s]+(.+)", line, re.IGNORECASE)
                if shpr_cnee_match:
                    shipper_lines.append(shpr_cnee_match.group(1).strip())
                    consignee_lines.append(shpr_cnee_match.group(2).strip())
                    # Record the position of CNEE: for splitting subsequent lines
                    cnee_pos = line.upper().find('CNEE')
                    if cnee_pos > 0:
                        cnee_column_pos = cnee_pos
                    collecting_addresses = True
                    continue

                # Check for SHPR: alone on line
                shpr_only = re.search(r"SHPR[:\s]+(.+)", line, re.IGNORECASE)
                if shpr_only and 'CNEE' not in line.upper():
                    shipper_lines.append(shpr_only.group(1).strip())
                    collecting_addresses = True
                    continue

                # Check for CNEE: alone on line
                cnee_only = re.search(r"CNEE[:\s]+(.+)", line, re.IGNORECASE)
                if cnee_only:
                    consignee_lines.append(cnee_only.group(1).strip())
                    collecting_addresses = True
                    continue

                # Collect continuation lines when in address collection mode
                if collecting_addresses and current_awb:
                    line_stripped = line.strip()

                    # Skip charge lines and other non-address content
                    skip_prefixes = ("INSURANCE", "PREMIUM", "DEMAND", "FUEL", "GOGREEN",
                                    "PROD ", "REFERENCE", "___", "---", "DATE:", "TOTAL")
                    if any(line_stripped.upper().startswith(p) for p in skip_prefixes):
                        continue

                    # Skip empty lines
                    if not line_stripped:
                        continue

                    # Split line into shipper (left) and consignee (right) columns
                    # Use the recorded CNEE column position or fall back to whitespace detection
                    if cnee_column_pos and len(line) >= cnee_column_pos:
                        left_part = line[:cnee_column_pos].strip()
                        right_part = line[cnee_column_pos:].strip()

                        # Clean up CNEE: prefix if still present
                        right_part = re.sub(r'^CNEE[:\s]*', '', right_part, flags=re.IGNORECASE).strip()

                        if left_part:
                            shipper_lines.append(left_part)
                        if right_part:
                            consignee_lines.append(right_part)
                    else:
                        # Fallback: split by large whitespace gap (10+ spaces)
                        parts = re.split(r'\s{10,}', line)
                        if len(parts) >= 2:
                            left_part = parts[0].strip()
                            right_part = parts[-1].strip()
                            if left_part:
                                shipper_lines.append(left_part)
                            if right_part:
                                consignee_lines.append(right_part)
                        elif len(parts) == 1 and parts[0].strip():
                            # Single column - check if it's indented (likely consignee only)
                            leading_spaces = len(line) - len(line.lstrip())
                            if leading_spaces > 40:
                                # Heavily indented = consignee column
                                consignee_lines.append(parts[0].strip())
                            else:
                                # Less indented = could be shipper
                                shipper_lines.append(parts[0].strip())

            # Save last AWB's data
            save_awb_addresses(current_awb, shipper_lines, consignee_lines)

            # Map product code to service type
            product_to_service = {
                'P': 'EXPRESS WORLDWIDE',
                'D': 'EXPRESS WORLDWIDE DOC',
                'X': 'EXPRESS ENVELOPE',
                'B': 'BREAKBULK EXPRESS',
                'K': 'EXPRESS 9:00',
                'E': 'EXPRESS 12:00',
                'Y': 'EXPRESS 12:00 DOC',
                'T': 'EXPRESS 10:30',
                'N': 'DOMESTIC EXPRESS',
                'G': 'ECONOMY SELECT',
                'W': 'ECONOMY SELECT DOC',
            }
            for awb, entry in awb_data_map.items():
                if entry.get("product_code") and entry["product_code"] in product_to_service:
                    entry["service_type"] = product_to_service[entry["product_code"]]

            # Convert to list and log results
            result["awb_entries"] = list(awb_data_map.values())

            if result["total_usd"] is not None:
                subtotal_sum = sum(
                    entry.get("total_amount") or 0 for entry in result["awb_entries"]
                )
                if subtotal_sum and abs(subtotal_sum - result["total_usd"]) > 1.0:
                    logger.warning(
                        "[OB] Total USD mismatch: header=%s vs sum=%s",
                        result["total_usd"],
                        round(subtotal_sum, 2)
                    )

            logger.info(f"[OB] Parsed {len(result['awb_entries'])} AWB entries:")
            for entry in result["awb_entries"]:
                logger.info(f"  - AWB {entry['awb_number']}: {entry.get('total_amount')} USD, "
                           f"SHPR: {entry.get('shipper_name')}, CNEE: {entry.get('consignee_name')}")

        except Exception as e:
            logger.error(f"[OB] Error parsing {pdf_path}: {e}")
            import traceback
            traceback.print_exc()

        return result

    @staticmethod
    def parse_antelope_invoice(pdf_path: str) -> dict:
        """
        Parse an Antelope DHL invoice (DHL25-xx-xxx format).

        These invoices link to OB documents via sequence number and provide
        the EUR conversion with exchange rate.

        Args:
            pdf_path: Path to the Antelope invoice PDF

        Returns:
            Dictionary with extracted data including sequence_number and exchange_rate
        """
        result = {
            "invoice_number": None,
            "is_credit_note": False,    # True for RDHL invoices (avoirs)
            "sequence_number": None,
            "invoice_date": None,
            "due_date": None,
            "shipment_count": None,
            "total_weight_kg": None,
            "total_weight_lb": None,
            "total_eur": None,
            "exchange_rate": None,
            "charges_breakdown": {},
            "payment_date": None,       # Date de paiement (Payé le...)
            "amount_due": None,         # Montant dû
        }

        try:
            logger.info(f"[ANTELOPE] Parsing: {pdf_path}")
            with pdfplumber.open(pdf_path) as pdf:
                if not pdf.pages:
                    logger.warning(f"[ANTELOPE] No pages in PDF: {pdf_path}")
                    return result

                text = ""
                for page in pdf.pages:
                    text += (page.extract_text() or "") + "\n"

                logger.debug(f"[ANTELOPE] Extracted text ({len(text)} chars)")

                # Invoice number: DHL25-12-202 or RDHL25-12-202 (credit note)
                inv_match = RE_ANTELOPE_INV.search(text)
                if inv_match:
                    result["invoice_number"] = inv_match.group(1)
                    # RDHL prefix indicates a credit note (avoir)
                    result["is_credit_note"] = result["invoice_number"].startswith("RDHL")
                    logger.info(f"[ANTELOPE] Found invoice: {result['invoice_number']} (credit_note={result['is_credit_note']})")

                # Sequence number: Numéro de séquence DHL : SBHR000009080 or SBHIR00010130
                seq_match = RE_ANTELOPE_SEQUENCE.search(text)
                if seq_match:
                    result["sequence_number"] = seq_match.group(1)
                    logger.info(f"[ANTELOPE] Found sequence: {result['sequence_number']}")

                # Invoice date: Date de la facture : 29/12/2025
                date_match = RE_ANTELOPE_DATE.search(text)
                if date_match:
                    try:
                        result["invoice_date"] = datetime.strptime(date_match.group(1), "%d/%m/%Y")
                        logger.debug(f"[ANTELOPE] Invoice date: {result['invoice_date']}")
                    except ValueError:
                        pass

                # Due date: Date d'échéance : 29/12/2025
                due_match = RE_ANTELOPE_DUE.search(text)
                if due_match:
                    try:
                        result["due_date"] = datetime.strptime(due_match.group(1), "%d/%m/%Y")
                    except ValueError:
                        pass

                # Shipment count: - Shipments : 2
                ship_match = re.search(r"-?\s*Shipments?\s*[:\s]+(\d+)", text, re.IGNORECASE)
                if ship_match:
                    result["shipment_count"] = int(ship_match.group(1))
                    logger.debug(f"[ANTELOPE] Shipments: {result['shipment_count']}")

                # Weight in kg: - Kilos : 17,27
                kg_match = re.search(r"-?\s*Kilos?\s*[:\s]+([\d,\.]+)", text, re.IGNORECASE)
                if kg_match:
                    result["total_weight_kg"] = _parse_amount(kg_match.group(1))

                # Weight in lb: - Pounds : 38
                lb_match = re.search(r"-?\s*Pounds?\s*[:\s]+([\d,\.]+)", text, re.IGNORECASE)
                if lb_match:
                    result["total_weight_lb"] = _parse_amount(lb_match.group(1))

                # Exchange rate: Taux EUR/USD de 1,1423
                # NOTE: PDF shows EUR/USD rate (1 EUR = X USD), but we need USD/EUR (1 USD = X EUR)
                # So we invert: USD/EUR = 1 / EUR/USD
                rate_match = RE_ANTELOPE_RATE.search(text)
                if rate_match:
                    eur_usd_rate = _parse_amount(rate_match.group(1))
                    if eur_usd_rate is not None and 0.5 < eur_usd_rate < 2.0:
                        # Invert to get USD/EUR rate
                        result["exchange_rate"] = round(1 / eur_usd_rate, 6)
                        logger.info(f"[ANTELOPE] EUR/USD rate from PDF: {eur_usd_rate}, converted to USD/EUR: {result['exchange_rate']}")
                    elif eur_usd_rate is not None:
                        logger.warning(f"[ANTELOPE] Parsed EUR/USD rate {eur_usd_rate} from '{rate_match.group(0)}' is outside valid range (0.5-2.0), ignoring")

                # Total EUR: Find the invoice total (NOT "Montant dû" which is amount remaining)
                # The yellow box shows "Total" with the full invoice amount
                # Look for standalone "Total" followed by amount (not "Total Excluding Taxes", etc.)

                # First, try to find "Total" at start of line or after whitespace, followed by amount
                # Use strict pattern to avoid capturing year+amount (e.g., "2026 251,05")
                # Pattern matches: "251,05" or "1 234,56" but NOT "2026 251,05"
                # Format: 1-3 digits, then optional groups of exactly 3 digits, then decimal
                # (?<!\d) = negative lookbehind ensures we don't start from middle of a year
                # Handles various Unicode spaces: regular space, non-breaking space (\xa0), narrow no-break space (\u202f)
                amount_pattern = r"((?<!\d)\d{1,3}(?:[\s\xa0\u202f]\d{3})*[,\.]\d{2})"
                total_match = re.search(r"(?:^|\n)\s*Total\s+" + amount_pattern + r"\s*€", text, re.MULTILINE)
                if total_match:
                    amount = _parse_amount(total_match.group(1))
                    # Sanity check: FRET invoice totals shouldn't exceed €100,000
                    if amount is not None and 0 < amount < 100000:
                        result["total_eur"] = amount
                        logger.info(f"[ANTELOPE] Total EUR (standalone Total): {amount}€")

                # Fallback: find all "Total...€" patterns and take the one that's NOT preceded by "Excluding" or similar
                if not result["total_eur"]:
                    total_matches = RE_ANTELOPE_TOTAL.findall(text)
                    logger.debug(f"[ANTELOPE] All 'Total...€' matches: {total_matches}")
                    if total_matches:
                        # Take the LAST total (the invoice total in the yellow box)
                        for amount_str in reversed(total_matches):
                            amount = _parse_amount(amount_str)
                            # Sanity check: FRET invoice totals shouldn't exceed €100,000
                            if amount is not None and 0 < amount < 100000:
                                result["total_eur"] = amount
                                logger.info(f"[ANTELOPE] Total EUR (last match): {amount}€")
                                break

                if not result["total_eur"]:
                    # Final fallback with strict sanity check (100k max for FRET invoices)
                    result["total_eur"] = _extract_last_eur_amount(
                        text,
                        excluded_keywords=["montant dû", "weight", "excl", "tax", "duty", "surcharge"],
                        max_amount=100000  # FRET invoices shouldn't exceed 100k€
                    )
                    if result["total_eur"] is None:
                        logger.warning(f"[ANTELOPE] No Total € found in {pdf_path}")

                # Payment status: "Payé le 02/01/2026" and "Montant dû: 0,00 €"
                payment_match = re.search(r"[Pp]ay[eé]\s+le\s+(\d{2}/\d{2}/\d{4})", text)
                if payment_match:
                    try:
                        result["payment_date"] = datetime.strptime(payment_match.group(1), "%d/%m/%Y")
                        logger.info(f"[ANTELOPE] Payment date: {result['payment_date']}")
                    except ValueError:
                        pass

                amount_due_match = re.search(r"[Mm]ontant\s+d[uû]\s*[:\s]*([\d\s,\.]+)\s*€", text)
                if amount_due_match:
                    result["amount_due"] = _parse_amount(amount_due_match.group(1))
                    if result["amount_due"] is not None:
                        logger.info(f"[ANTELOPE] Amount due: {result['amount_due']}€")

                # Extract charge breakdowns
                charge_patterns = [
                    (r"-?\s*Total\s+Weight\s+Charges?\s*[:\s]+([\d,\.]+)", "weight_charges"),
                    (r"-?\s*Weight\s+Charges?\s+Discount\s*[:\s]+(-?[\d,\.]+)", "weight_discount"),
                    (r"-?\s*Fuel\s+Surcharge\s*[:\s]+([\d,\.]+)", "fuel_surcharge"),
                    (r"-?\s*Insurance\s+Surcharge\s*[:\s]+([\d,\.]+)", "insurance_surcharge"),
                    (r"-?\s*Other\s+Services?\s+and\s+Surcharges?\s*[:\s]+([\d,\.]+)", "other_surcharges"),
                    (r"-?\s*Other\s+Discounts?\s*[:\s]+(-?[\d,\.]+)", "other_discounts"),
                    (r"-?\s*Periodic\s+Fees?\s*[:\s]+([\d,\.]+)", "periodic_fees"),
                    (r"-?\s*Total\s+Excluding\s+Taxes?\s*[:\s]+([\d,\.]+)", "total_excl_tax"),
                    (r"-?\s*Duty\s+and\s+Taxes?\s*[:\s]+([\d,\.]+)", "duty_taxes"),
                ]

                for pattern, key in charge_patterns:
                    match = re.search(pattern, text, re.IGNORECASE)
                    if match:
                        parsed = _parse_amount(match.group(1))
                        if parsed is not None:
                            result["charges_breakdown"][key] = parsed

                if result["charges_breakdown"]:
                    logger.debug(f"[ANTELOPE] Charges: {result['charges_breakdown']}")

        except Exception as e:
            logger.error(f"[ANTELOPE] Error parsing {pdf_path}: {e}")
            import traceback
            traceback.print_exc()

        return result

    @staticmethod
    def _parse_shipper_block(entry: dict, lines: list):
        """Parse shipper information from collected lines."""
        if not lines:
            return

        # First line usually contains name / company
        first_line = lines[0]
        name_parts = first_line.split('/')
        if name_parts:
            entry["shipper_name"] = name_parts[0].strip()

        # Look for city/country in remaining lines
        all_text = ' '.join(lines)

        # Common patterns for address parsing
        # Look for country codes or common country names
        country_pattern = re.search(
            r"\b(FRANCE|GUADELOUPE|MARTINIQUE|GUYANE|REUNION|USA|US|FR|GP|MQ|GF|RE|SXM|BL|MF)\b",
            all_text, re.IGNORECASE
        )
        if country_pattern:
            entry["shipper_country"] = country_pattern.group(1).upper()

        # Build address from remaining lines
        if len(lines) > 1:
            entry["shipper_address"] = ' '.join(lines[1:]).strip()

    @staticmethod
    def _parse_consignee_block(entry: dict, lines: list):
        """Parse consignee information from collected lines."""
        if not lines:
            return

        # First line usually contains name
        first_line = lines[0]
        name_parts = first_line.split('/')
        if name_parts:
            entry["consignee_name"] = name_parts[0].strip()

        # Look for city/country
        all_text = ' '.join(lines)

        country_pattern = re.search(
            r"\b(FRANCE|GUADELOUPE|MARTINIQUE|GUYANE|REUNION|USA|US|FR|GP|MQ|GF|RE|SXM|BL|MF)\b",
            all_text, re.IGNORECASE
        )
        if country_pattern:
            entry["consignee_country"] = country_pattern.group(1).upper()

        # Build address from remaining lines
        if len(lines) > 1:
            entry["consignee_address"] = ' '.join(lines[1:]).strip()

    @staticmethod
    def extract_awbs_from_text(text: str) -> list[str]:
        """
        Extract all AWB numbers from text.

        AWB numbers are 10-digit sequences.

        Args:
            text: Text to search

        Returns:
            List of unique AWB numbers found
        """
        awb_pattern = re.compile(r"\b(\d{10})\b")
        matches = awb_pattern.findall(text)
        # Return unique values while preserving order
        seen = set()
        unique = []
        for awb in matches:
            if awb not in seen:
                seen.add(awb)
                unique.append(awb)
        return unique

    @staticmethod
    def determine_document_type(filename: str) -> str:
        """
        Determine if a document is OB (Outbound) or IB (Inbound).

        Args:
            filename: Document filename

        Returns:
            'OB', 'IB', or 'OTHER'
        """
        filename_upper = filename.upper()
        if "OB_" in filename_upper or "OB " in filename_upper:
            return "OB"
        elif "IB_" in filename_upper or "IB " in filename_upper:
            return "IB"
        return "OTHER"

    @staticmethod
    def parse_shipping_receipt(pdf_path: str) -> dict:
        """
        Parse a DHL shipping receipt (Reçu d'expédition) PDF.

        These are the receipts generated when creating a shipment on MyDHL+.
        They contain estimated pricing that can be compared with actual invoice amounts.

        Extracts:
        - awb_number: N° de bordereau (10 digits)
        - ship_date: Date de l'envoi
        - estimated_delivery: Date de livraison estimée
        - estimated_rate_usd: Tarif estimé (USD)
        - origin info: shipper name, address, city, country
        - destination info: consignee name, address, city, country
        - weight_actual: Poids total
        - weight_volumetric: Poids volumétrique
        - weight_billable: Poids facturable
        - insured_value_usd: Montant assuré
        - declared_value_usd: Valeur déclarée
        - service_type: Express Worldwide, etc.
        - description: Description du contenu
        """
        result = {
            "awb_number": None,
            "ship_date": None,
            "estimated_delivery": None,
            "estimated_rate_usd": None,
            "shipper_name": None,
            "shipper_address": None,
            "shipper_city": None,
            "shipper_country": None,
            "consignee_name": None,
            "consignee_address": None,
            "consignee_city": None,
            "consignee_country": None,
            "consignee_country_code": None,
            "weight_actual": None,
            "weight_actual_lbs": None,
            "weight_volumetric": None,
            "weight_volumetric_lbs": None,
            "weight_billable": None,
            "weight_billable_lbs": None,
            "insured_value_usd": None,
            "declared_value_usd": None,
            "service_type": None,
            "pieces": None,
            "description": None,
            "incoterm": None,
        }

        try:
            logger.info(f"[RECEIPT] Parsing shipping receipt: {pdf_path}")

            # Extract text from PDF
            full_text = ""
            try:
                doc = fitz.open(pdf_path)
                for page in doc:
                    full_text += page.get_text() + "\n"
                doc.close()
            except Exception as e:
                logger.warning(f"[RECEIPT] PyMuPDF failed, falling back to pdfplumber: {e}")
                with pdfplumber.open(pdf_path) as pdf:
                    for page in pdf.pages:
                        full_text += (page.extract_text() or "") + "\n"

            # Fix doubled characters if needed
            full_text = _fix_doubled_text(full_text)
            logger.debug(f"[RECEIPT] Full text:\n{full_text[:2000]}")

            # ============ AWB NUMBER ============
            # N° de bordereau: 1179837223 or Numéro de bordereau
            # Handle both same-line and multi-line formats
            awb_patterns = [
                r"N[°o]\s*de\s*bordereau\s*[:\s]*(\d{10})",
                r"Num[ée]ro\s*de\s*bordereau\s*[:\s]*(\d{10})",
                r"Waybill\s*(?:Number|No\.?)[:\s]*(\d{10})",
                # Multi-line: label on one line, value on next
                r"N[°o]\s*de\s*bordereau\s*:\s*\n\s*(\d{10})",
            ]
            for pattern in awb_patterns:
                match = re.search(pattern, full_text, re.IGNORECASE | re.MULTILINE)
                if match:
                    result["awb_number"] = match.group(1)
                    logger.info(f"[RECEIPT] AWB: {result['awb_number']}")
                    break

            # Fallback: look for 10-digit number after "bordereau" line
            if not result["awb_number"]:
                lines = full_text.split('\n')
                for i, line in enumerate(lines):
                    if 'bordereau' in line.lower() and i + 1 < len(lines):
                        next_line = lines[i + 1].strip()
                        if re.match(r'^\d{10}$', next_line):
                            result["awb_number"] = next_line
                            logger.info(f"[RECEIPT] AWB (fallback): {result['awb_number']}")
                            break

            # ============ SHIP DATE ============
            # Date de l'envoi: 2026-01-20 or Date of Shipment
            date_patterns = [
                r"Date\s*de\s*l['\u2019]?\s*envoi\s*[:\s]*(\d{4}-\d{2}-\d{2})",
                r"Date\s*de\s*l['\u2019]?\s*envoi\s*[:\s]*(\d{2}/\d{2}/\d{4})",
                r"Date\s*of\s*Shipment\s*[:\s]*(\d{4}-\d{2}-\d{2})",
                r"Date\s*of\s*Shipment\s*[:\s]*(\d{2}/\d{2}/\d{4})",
            ]
            for pattern in date_patterns:
                match = re.search(pattern, full_text, re.IGNORECASE)
                if match:
                    date_str = match.group(1)
                    try:
                        if "-" in date_str:
                            result["ship_date"] = datetime.strptime(date_str, "%Y-%m-%d").date()
                        else:
                            result["ship_date"] = datetime.strptime(date_str, "%d/%m/%Y").date()
                        logger.info(f"[RECEIPT] Ship date: {result['ship_date']}")
                    except ValueError:
                        pass
                    break

            # Fallback for multi-line format: look for date after "envoi" line
            if not result["ship_date"]:
                lines = full_text.split('\n')
                for i, line in enumerate(lines):
                    if 'envoi' in line.lower() and 'date' in line.lower() and i + 1 < len(lines):
                        next_line = lines[i + 1].strip()
                        # Try YYYY-MM-DD format
                        date_match = re.match(r'^(\d{4}-\d{2}-\d{2})$', next_line)
                        if date_match:
                            try:
                                result["ship_date"] = datetime.strptime(date_match.group(1), "%Y-%m-%d").date()
                                logger.info(f"[RECEIPT] Ship date (fallback): {result['ship_date']}")
                            except ValueError:
                                pass
                            break
                        # Try DD/MM/YYYY format
                        date_match = re.match(r'^(\d{2}/\d{2}/\d{4})$', next_line)
                        if date_match:
                            try:
                                result["ship_date"] = datetime.strptime(date_match.group(1), "%d/%m/%Y").date()
                                logger.info(f"[RECEIPT] Ship date (fallback): {result['ship_date']}")
                            except ValueError:
                                pass
                            break

            # ============ ESTIMATED DELIVERY ============
            # Date de livraison estimée: Thursday, 22 Jan, 2026
            delivery_patterns = [
                r"Date\s*de\s*livraison\s*estim[ée]e\s*[:\s]*(?:\w+,\s*)?(\d{1,2}\s+\w+,?\s*\d{4})",
                r"Estimated\s*Delivery\s*Date\s*[:\s]*(?:\w+,\s*)?(\d{1,2}\s+\w+,?\s*\d{4})",
            ]
            for pattern in delivery_patterns:
                match = re.search(pattern, full_text, re.IGNORECASE)
                if match:
                    date_str = match.group(1).replace(",", "")
                    # Parse "22 Jan 2026" format
                    try:
                        result["estimated_delivery"] = datetime.strptime(date_str, "%d %b %Y").date()
                        logger.info(f"[RECEIPT] Estimated delivery: {result['estimated_delivery']}")
                    except ValueError:
                        try:
                            result["estimated_delivery"] = datetime.strptime(date_str, "%d %B %Y").date()
                            logger.info(f"[RECEIPT] Estimated delivery: {result['estimated_delivery']}")
                        except ValueError:
                            pass
                    break

            # ============ ESTIMATED RATE ============
            # Tarif estimé: 209.72 USD or Estimated Rate
            rate_patterns = [
                r"Tarif\s*estim[ée]\s*[:\s]*([\d\s,\.]+)\s*USD",
                r"Estimated\s*Rate\s*[:\s]*([\d\s,\.]+)\s*USD",
            ]
            for pattern in rate_patterns:
                match = re.search(pattern, full_text, re.IGNORECASE)
                if match:
                    amount = _parse_amount(match.group(1))
                    if amount and amount < 50000:  # Sanity check
                        result["estimated_rate_usd"] = amount
                        logger.info(f"[RECEIPT] Estimated rate: {result['estimated_rate_usd']} USD")
                    break

            # ============ DECLARED VALUE ============
            # Valeur déclarée: 380.00 USD
            declared_patterns = [
                r"Valeur\s*d[ée]clar[ée]e\s*[:\s]*([\d\s,\.]+)\s*USD",
                r"Declared\s*Value\s*[:\s]*([\d\s,\.]+)\s*USD",
            ]
            for pattern in declared_patterns:
                match = re.search(pattern, full_text, re.IGNORECASE)
                if match:
                    amount = _parse_amount(match.group(1))
                    if amount:
                        result["declared_value_usd"] = amount
                        logger.info(f"[RECEIPT] Declared value: {result['declared_value_usd']} USD")
                    break

            # ============ INSURED VALUE ============
            # Montant assuré: 380.00 USD
            insured_patterns = [
                r"Montant\s*assur[ée]\s*[:\s]*([\d\s,\.]+)\s*USD",
                r"Insured\s*(?:Amount|Value)\s*[:\s]*([\d\s,\.]+)\s*USD",
            ]
            for pattern in insured_patterns:
                match = re.search(pattern, full_text, re.IGNORECASE)
                if match:
                    amount = _parse_amount(match.group(1))
                    if amount:
                        result["insured_value_usd"] = amount
                        logger.info(f"[RECEIPT] Insured value: {result['insured_value_usd']} USD")
                    break

            # ============ SERVICE TYPE ============
            # Service: EXPRESS WORLDWIDE
            service_patterns = [
                r"Service\s*[:\s]*([A-Z][A-Z\s]+(?:WORLDWIDE|EXPRESS|DOCUMENT|FREIGHT))",
                r"Service\s*[:\s]*(EXPRESS\s+\w+)",
            ]
            for pattern in service_patterns:
                match = re.search(pattern, full_text, re.IGNORECASE)
                if match:
                    result["service_type"] = match.group(1).strip()
                    logger.info(f"[RECEIPT] Service: {result['service_type']}")
                    break

            # ============ WEIGHTS ============
            # Poids total: 5.95lbs, Poids volumétrique: 21.48lbs, Poids facturable: 22.00lbs
            # NOTE: DHL PDFs contain weights in LBS - we store both LBS (original) and KG (converted)
            weight_actual_match = re.search(r"Poids\s*total\s*[:\s]*([\d,\.]+)\s*(lbs?|kg)", full_text, re.IGNORECASE)
            if weight_actual_match:
                weight_value = _parse_amount(weight_actual_match.group(1))
                weight_unit = weight_actual_match.group(2).lower()
                if weight_unit.startswith("lb"):
                    result["weight_actual_lbs"] = weight_value
                    result["weight_actual"] = lbs_to_kg(weight_value)
                else:
                    result["weight_actual"] = weight_value
                    result["weight_actual_lbs"] = None

            weight_vol_match = re.search(r"Poids\s*volum[ée]trique\s*[:\s]*([\d,\.]+)\s*(lbs?|kg)", full_text, re.IGNORECASE)
            if weight_vol_match:
                weight_value = _parse_amount(weight_vol_match.group(1))
                weight_unit = weight_vol_match.group(2).lower()
                if weight_unit.startswith("lb"):
                    result["weight_volumetric_lbs"] = weight_value
                    result["weight_volumetric"] = lbs_to_kg(weight_value)
                else:
                    result["weight_volumetric"] = weight_value
                    result["weight_volumetric_lbs"] = None

            weight_bill_match = re.search(r"Poids\s*facturable\s*[:\s]*([\d,\.]+)\s*(lbs?|kg)", full_text, re.IGNORECASE)
            if weight_bill_match:
                weight_value = _parse_amount(weight_bill_match.group(1))
                weight_unit = weight_bill_match.group(2).lower()
                if weight_unit.startswith("lb"):
                    result["weight_billable_lbs"] = weight_value
                    result["weight_billable"] = lbs_to_kg(weight_value)
                else:
                    result["weight_billable"] = weight_value
                    result["weight_billable_lbs"] = None

            # ============ PIECES ============
            # Nombre de colis: 1
            pieces_match = re.search(r"Nombre\s*de\s*colis\s*[:\s]*(\d+)", full_text, re.IGNORECASE)
            if pieces_match:
                result["pieces"] = int(pieces_match.group(1))

            # ============ INCOTERM ============
            # Incoterm: DAP
            incoterm_match = re.search(r"Incoterm\s*[:\s]*(\w+)", full_text, re.IGNORECASE)
            if incoterm_match:
                result["incoterm"] = incoterm_match.group(1).upper()

            # ============ DESCRIPTION ============
            # Description du contenu: handbag
            desc_patterns = [
                r"Description\s*du\s*contenu\s*[:\s]*([^\n]+)",
                r"Content\s*Description\s*[:\s]*([^\n]+)",
            ]
            for pattern in desc_patterns:
                match = re.search(pattern, full_text, re.IGNORECASE)
                if match:
                    result["description"] = match.group(1).strip()
                    logger.info(f"[RECEIPT] Description: {result['description']}")
                    break

            # ============ COLUMN-BASED PARSER ============
            # The PDF has labels in one column, values in another column
            # They appear as: Label1, Label2, ... LabelN, Value1, Value2, ... ValueN
            lines = [l.strip() for l in full_text.split('\n') if l.strip()]

            # Find "Détails de l'envoi" section - labels then values
            detail_labels = []
            detail_values = []
            in_details = False
            collecting_labels = True

            for i, line in enumerate(lines):
                if "Détails de l'envoi" in line or "Détails de l\u2019envoi" in line:
                    in_details = True
                    collecting_labels = True
                    continue
                elif "Informations internationales" in line or "Facturation" in line:
                    in_details = False
                    continue

                if in_details:
                    # Labels end with ":" and values don't
                    if line.endswith(':'):
                        if not collecting_labels:
                            # We've moved past labels, stop collecting
                            in_details = False
                            continue
                        detail_labels.append(line[:-1])  # Remove trailing ":"
                    else:
                        collecting_labels = False
                        detail_values.append(line)

            # Map labels to values (1:1 correspondence)
            label_field_map = {
                "Date de l'envoi": "ship_date",
                "N° de bordereau": "awb_number",
                "Service": "service_type",
                "Nombre de colis": "pieces",
                "Poids total": "weight_actual",
                "Poids volumétrique": "weight_volumetric",
                "Poids facturable": "weight_billable",
                "Montant assuré": "insured_value_usd",
                "Incoterm": "incoterm",
            }

            for idx, label in enumerate(detail_labels):
                if idx >= len(detail_values):
                    break
                value = detail_values[idx]
                field_name = label_field_map.get(label)

                if not field_name or result.get(field_name):
                    continue

                if field_name == "awb_number" and re.match(r'^\d{10}$', value):
                    result["awb_number"] = value
                    logger.info(f"[RECEIPT] AWB (column): {value}")
                elif field_name == "ship_date":
                    try:
                        if "-" in value:
                            result["ship_date"] = datetime.strptime(value, "%Y-%m-%d").date()
                        else:
                            result["ship_date"] = datetime.strptime(value, "%d/%m/%Y").date()
                        logger.info(f"[RECEIPT] Ship date (column): {result['ship_date']}")
                    except ValueError:
                        pass
                elif field_name == "service_type":
                    result["service_type"] = value
                elif field_name == "pieces":
                    try:
                        result["pieces"] = int(value)
                    except ValueError:
                        pass
                elif field_name in ("weight_actual", "weight_volumetric", "weight_billable"):
                    weight_match = re.match(r'^([\d,\.]+)\s*(lbs?|kg)?', value, re.IGNORECASE)
                    if weight_match:
                        weight_value = _parse_amount(weight_match.group(1))
                        weight_unit = (weight_match.group(2) or "lbs").lower()
                        lbs_field = field_name + "_lbs"
                        if weight_unit.startswith("lb"):
                            result[lbs_field] = weight_value
                            result[field_name] = lbs_to_kg(weight_value)
                        else:
                            result[field_name] = weight_value
                            result[lbs_field] = None
                elif field_name == "insured_value_usd":
                    amount_match = re.match(r'^([\d,\.]+)\s*USD', value, re.IGNORECASE)
                    if amount_match:
                        result[field_name] = _parse_amount(amount_match.group(1))
                elif field_name == "incoterm" and re.match(r'^[A-Z]{3,4}$', value):
                    result["incoterm"] = value

            # ============ INTERNATIONAL INFO SECTION ============
            # Parse "Informations internationales" section for delivery date, declared value
            intl_labels = []
            intl_values = []
            in_intl = False
            collecting_labels = True

            for line in lines:
                if "Informations internationales" in line:
                    in_intl = True
                    collecting_labels = True
                    continue
                elif "Facturation" in line:
                    in_intl = False
                    continue

                if in_intl:
                    if line.endswith(':'):
                        if not collecting_labels:
                            in_intl = False
                            continue
                        intl_labels.append(line[:-1])
                    else:
                        collecting_labels = False
                        intl_values.append(line)

            intl_field_map = {
                "Valeur déclarée": "declared_value_usd",
                "Date de livraison estimée": "estimated_delivery",
            }

            for idx, label in enumerate(intl_labels):
                if idx >= len(intl_values):
                    break
                value = intl_values[idx]
                field_name = intl_field_map.get(label)

                if not field_name or result.get(field_name):
                    continue

                if field_name == "declared_value_usd":
                    amount_match = re.match(r'^([\d,\.]+)\s*USD', value, re.IGNORECASE)
                    if amount_match:
                        result["declared_value_usd"] = _parse_amount(amount_match.group(1))
                elif field_name == "estimated_delivery":
                    # Parse "Thursday, 22 Jan, 2026" format
                    date_match = re.match(r'(?:\w+,\s*)?(\d{1,2})\s+(\w+),?\s*(\d{4})', value)
                    if date_match:
                        day, month, year = date_match.groups()
                        try:
                            result["estimated_delivery"] = datetime.strptime(
                                f"{day} {month} {year}", "%d %b %Y"
                            ).date()
                            logger.info(f"[RECEIPT] Est. delivery (column): {result['estimated_delivery']}")
                        except ValueError:
                            pass

            # ============ EXTRACT SHIPPER/CONSIGNEE FROM STRUCTURE ============
            # The PDF has two columns: "Origine de l'envoi" (left) and "Destination de l'envoi" (right)
            # When extracted as text, the headers appear first, then origin data, then destination data
            # Structure: Header1, Header2, Origin1...OriginN, Dest1...DestN, "Détails de l'envoi"

            # Find the indices of key markers
            header_indices = []
            details_idx = None

            for i, line in enumerate(lines):
                if "Origine de l'envoi" in line or "Destination de l'envoi" in line:
                    header_indices.append(i)
                elif "Détails de l'envoi" in line or "Détails de l\u2019envoi" in line:
                    details_idx = i
                    break

            # Extract address block (between last header and "Détails")
            if header_indices and details_idx:
                start_idx = max(header_indices) + 1
                address_lines = lines[start_idx:details_idx]

                # Split into origin and destination
                # The origin (shipper) section includes St. Barthelemy address, phone, email
                # The destination (consignee) starts after the last contact info of origin
                # Look for email as the definitive end of origin section
                split_idx = 0
                for i, line in enumerate(address_lines):
                    # Email marks the end of origin section (alan@strok.fr)
                    if '@' in line:
                        split_idx = i + 1
                        break

                # If no email found, look for phone after St. Barthelemy
                if split_idx == 0:
                    found_sbh = False
                    for i, line in enumerate(address_lines):
                        if 'barthelemy' in line.lower() or 'GUSTAVIA' in line:
                            found_sbh = True
                        if found_sbh and line.startswith('+'):
                            split_idx = i + 1
                            break

                # Fallback: split in half if no markers found
                if split_idx == 0:
                    split_idx = len(address_lines) // 2

                origin_lines = address_lines[:split_idx]
                dest_lines = address_lines[split_idx:]

                # Filter out phone numbers and emails from address lines
                def filter_contact_info(lines_list):
                    return [l for l in lines_list if not l.startswith('+') and '@' not in l]

                origin_clean = filter_contact_info(origin_lines)
                dest_clean = filter_contact_info(dest_lines)

                # Parse origin (shipper) - SAS SEAM, etc.
                if origin_clean and not result.get('shipper_name'):
                    result['shipper_name'] = origin_clean[0]
                    if len(origin_clean) > 1:
                        result['shipper_address'] = origin_clean[1]
                    for ol in origin_clean:
                        if 'barthelemy' in ol.lower():
                            result['shipper_country'] = ol

                # Parse destination (consignee) - the customer (Alex Urdea, etc.)
                # Structure typically: Name, Address Line 1, City/State/ZIP, Country
                if dest_clean and not result.get('consignee_name'):
                    # Known country patterns to identify the country line
                    country_patterns = ['United States', 'France', 'America', 'Kingdom',
                                       'Germany', 'Canada', 'Australia', 'Netherlands',
                                       'Belgium', 'Switzerland', 'Italy', 'Spain',
                                       'Guadeloupe', 'Martinique', 'Guyane', 'Reunion']

                    # Find which line is the country
                    country_idx = -1
                    for i, dl in enumerate(dest_clean):
                        if any(c.lower() in dl.lower() for c in country_patterns):
                            country_idx = i
                            result['consignee_country'] = dl
                            break

                    # First non-duplicate line is the name
                    start_idx = 0
                    result['consignee_name'] = dest_clean[0]
                    if len(dest_clean) > 1 and dest_clean[1] == dest_clean[0]:
                        start_idx = 1  # Skip duplicate name

                    # Collect all address lines between name and country
                    address_lines_list = []
                    city_line = None

                    for i in range(start_idx + 1, len(dest_clean)):
                        line = dest_clean[i]
                        # Skip if this is the country line
                        if i == country_idx:
                            continue
                        # Check if this looks like a city/state/zip line (contains ZIP code pattern)
                        # US pattern: "11771 OYSTER BAY NEW YORK" or "NEW YORK NY 10001"
                        # FR pattern: "75001 PARIS"
                        if re.match(r'^\d{4,5}\s+[A-Z]', line) or re.search(r'\b[A-Z]{2}\s+\d{5}\b', line):
                            city_line = line
                            address_lines_list.append(line)
                        else:
                            address_lines_list.append(line)

                    # Set full address (all lines joined)
                    if address_lines_list:
                        result['consignee_address'] = ' | '.join(address_lines_list)

                    # Extract city from city line (the part after the ZIP code usually)
                    if city_line:
                        # Try to extract city: "11771 OYSTER BAY NEW YORK" -> "OYSTER BAY"
                        city_match = re.match(r'^\d{4,5}\s+(.+?)(?:\s+[A-Z]{2,})?$', city_line)
                        if city_match:
                            city_part = city_match.group(1).strip()
                            # Remove state abbreviation if present at end
                            city_part = re.sub(r'\s+[A-Z]{2}$', '', city_part)
                            result['consignee_city'] = city_part
                        else:
                            result['consignee_city'] = city_line

                    # Get country code from country name
                    if result.get('consignee_country'):
                        result['consignee_country_code'] = get_country_code(result['consignee_country'])
                        logger.info(f"[RECEIPT] Country '{result['consignee_country']}' -> Code '{result.get('consignee_country_code')}'")

                logger.info(f"[RECEIPT] Origin: {result.get('shipper_name')}, Destination: {result.get('consignee_name')}, Address: {result.get('consignee_address')}, City: {result.get('consignee_city')}")

            logger.info(f"[RECEIPT] Parsing complete: AWB={result['awb_number']}, Rate={result['estimated_rate_usd']} USD")

        except Exception as e:
            logger.error(f"[RECEIPT] Error parsing shipping receipt {pdf_path}: {e}")
            import traceback
            traceback.print_exc()

        return result


def test_parser():
    """Test PDF parsing on sample files."""
    import sys

    if len(sys.argv) < 2:
        print("Usage: python pdf_parser.py <pdf_file>")
        return

    pdf_path = sys.argv[1]
    filename = Path(pdf_path).name

    if filename.startswith("FDDQ"):
        print("Parsing as FDDQ invoice...")
        result = PdfParser.parse_fddq(pdf_path)
        for key, value in result.items():
            print(f"  {key}: {value}")
    elif "OB_" in filename or "IB_" in filename or "OB " in filename or "IB " in filename:
        print("Parsing as OB/IB document...")
        entries = PdfParser.parse_ob_ib(pdf_path)
        print(f"Found {len(entries)} AWB entries:")
        for entry in entries:
            print(f"  AWB {entry['awb_number']}: {entry['origin']} -> {entry['destination']}, "
              f"{entry['weight']}kg, Total: {entry['total_amount']}")
    else:
        print("Unknown document type, extracting AWBs...")
        with pdfplumber.open(pdf_path) as pdf:
            text = ""
            for page in pdf.pages:
                text += (page.extract_text() or "") + "\n"
        awbs = PdfParser.extract_awbs_from_text(text)
        print(f"Found {len(awbs)} AWB numbers: {awbs}")


if __name__ == "__main__":
    test_parser()
