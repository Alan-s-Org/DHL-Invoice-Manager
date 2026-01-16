"""PDF parsing utilities for extracting AWB data from DHL documents."""
import re
from datetime import datetime
from pathlib import Path
from typing import Optional
import pdfplumber


# Pre-compiled regex patterns for better performance (compiled once at module load)
# FDDQ patterns
RE_FDDQ_INVOICE = re.compile(r"(FDDQ\d{2}-\d+)")
RE_FDDQ_AWB = re.compile(r"AWB[:\s]*[\n\s]*(\d{10})", re.IGNORECASE)
RE_FDDQ_DDQ_REF = re.compile(r"(DDQ\d{6}-\d+)")
RE_FDDQ_TOTAL_TTC = re.compile(r"Total\s+TTC\s*[:\s]*([\d\s]+[,.][\d]{2})\s*€?", re.IGNORECASE)
RE_FDDQ_A_PAYER = re.compile(r"(?:NET\s+)?[AÀ]\s*PAYER\s*[:\s]*([\d\s]+[,.][\d]{2})\s*€?", re.IGNORECASE)
RE_FDDQ_CUSTOMS = re.compile(r"[Vv]aleur\s+en\s+douane[:\s]*([\d\s,]+)")
RE_FDDQ_DATE = re.compile(r"[Dd]ate\s+(?:de\s+)?facture[:\s]*(\d{2}/\d{2}/\d{4})")

# OB patterns
RE_OB_SEQUENCE = re.compile(r"SEQUENCE\s*NO[.:]?\s*([A-Z]{4}\d+)", re.IGNORECASE)
RE_OB_ACCOUNT = re.compile(r"ACCOUNT\s*NO[.:]?\s*(\d+)", re.IGNORECASE)
RE_OB_INV_DATE = re.compile(r"INVOICE\s*DATE[.:]?\s*(\d{2}/\d{2}/\d{4})", re.IGNORECASE)
RE_OB_DUE_DATE = re.compile(r"DUE\s*DATE[.:]?\s*(\d{2}/\d{2}/\d{4})", re.IGNORECASE)
RE_OB_TOTAL_USD = re.compile(r"TOTAL\s+USD\s+([\d,]+\.?\d*)", re.IGNORECASE)

# Antelope patterns
RE_ANTELOPE_INV = re.compile(r"(DHL\d{2}-\d{2}-\d+)")
RE_ANTELOPE_SEQUENCE = re.compile(r"[Nn]um[eé]ro\s+de\s+s[eé]quence\s+DHL\s*[:\s]+([A-Z]{4}\d+)")
RE_ANTELOPE_DATE = re.compile(r"[Dd]ate\s+de\s+la\s+facture\s*[:\s]+(\d{2}/\d{2}/\d{4})")
RE_ANTELOPE_DUE = re.compile(r"[Dd]ate\s+d['\u2019]?[eé]ch[eé]ance\s*[:\s]+(\d{2}/\d{2}/\d{4})")
RE_ANTELOPE_RATE = re.compile(r"[Tt]aux\s+EUR/USD\s+(?:de\s+)?([\d,\.]+)")
RE_ANTELOPE_TOTAL = re.compile(r"[Tt]otal\s+([\d\s,\.]+)\s*€")

# General patterns
RE_10_DIGIT = re.compile(r"\b(\d{10})\b")
RE_AMOUNT_EUR = re.compile(r"([\d\s]+[,.][\d]{2})\s*€")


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
            "invoice_date": None,
        }

        try:
            with pdfplumber.open(pdf_path) as pdf:
                if not pdf.pages:
                    return result

                text = pdf.pages[0].extract_text() or ""

                # Extract invoice number (FDDQ26-00753)
                invoice_match = re.search(r"(FDDQ\d{2}-\d+)", text)
                if invoice_match:
                    result["invoice_number"] = invoice_match.group(1)

                # Extract AWB number - try multiple patterns
                # Pattern 1: AWB: followed by 10 digits (with possible newline/spaces)
                awb_match = re.search(r"AWB[:\s]*[\n\s]*(\d{10})", text, re.IGNORECASE)
                if awb_match:
                    result["awb_number"] = awb_match.group(1)
                else:
                    # Pattern 2: Look for 10-digit number near DDQ reference
                    # In FDDQ invoices, AWB is usually near DDQ reference
                    ddq_area = re.search(r"DDQ\d{6}-\d+[\s\n]*(\d{10})", text)
                    if ddq_area:
                        result["awb_number"] = ddq_area.group(1)
                    else:
                        # Pattern 3: Find all 10-digit numbers and take the first one
                        # that's not a phone number or other obvious non-AWB
                        all_10digit = re.findall(r"\b(\d{10})\b", text)
                        for num in all_10digit:
                            # AWB numbers typically don't start with 0 or 1
                            if num[0] not in ('0', '1'):
                                result["awb_number"] = num
                                break

                # Extract DDQ reference (DDQ202601-01594)
                ddq_match = re.search(r"(DDQ\d{6}-\d+)", text)
                if ddq_match:
                    result["ddq_reference"] = ddq_match.group(1)

                # Extract the invoice total (amount to pay) from the yellow box
                # NOT the customs value total - that's a different amount
                # The invoice total is typically labeled "Total", "Total TTC", or "A payer"
                # and appears at the bottom of the invoice with € symbol
                amount_found = False

                # Strategy 1: Look for explicit "Total TTC", "NET A PAYER", "A PAYER"
                # These are unambiguous invoice total labels
                explicit_total_patterns = [
                    r"(?:NET\s+)?[AÀ]\s*PAYER\s*[:\s]*([\d\s]+[,.][\d]{2})\s*€?",
                    r"Total\s+TTC\s*[:\s]*([\d\s]+[,.][\d]{2})\s*€?",
                    r"Montant\s+total\s*[:\s]*([\d\s]+[,.][\d]{2})\s*€?",
                    r"TOTAL\s+FACTURE\s*[:\s]*([\d\s]+[,.][\d]{2})\s*€?",
                ]

                for pattern in explicit_total_patterns:
                    match = re.search(pattern, text, re.IGNORECASE)
                    if match:
                        amount_str = match.group(1).replace(" ", "").replace(",", ".")
                        try:
                            amount = float(amount_str)
                            # FDDQ amounts are typically between 1€ and 500€
                            if 0.01 < amount < 10000:
                                result["total_amount"] = amount
                                amount_found = True
                                break
                        except ValueError:
                            continue

                # Strategy 2: Look for the LAST "Total" line with € symbol
                # The invoice total appears at the bottom, customs total appears earlier
                if not amount_found:
                    # Find all Total lines with amounts
                    total_lines = re.findall(
                        r"Total[^\n€]*([\d\s]+[,.][\d]{2})\s*€",
                        text,
                        re.IGNORECASE
                    )
                    if total_lines:
                        # Take the LAST total (invoice total is at bottom)
                        amount_str = total_lines[-1].replace(" ", "").replace(",", ".")
                        try:
                            amount = float(amount_str)
                            if 0.01 < amount < 10000:
                                result["total_amount"] = amount
                                amount_found = True
                        except ValueError:
                            pass

                # Strategy 3: Table extraction - look for invoice total row
                # Skip rows containing "douane" as those are customs values
                if not amount_found:
                    try:
                        tables = pdf.pages[0].extract_tables()
                        candidate_amounts = []

                        for table in tables:
                            for row in table:
                                if not row:
                                    continue
                                row_text = ' '.join([str(cell) if cell else '' for cell in row]).lower()

                                # Skip customs value rows
                                if 'douane' in row_text or 'déclaré' in row_text or 'declare' in row_text:
                                    continue

                                # Look for "Total" row
                                if 'total' in row_text:
                                    for cell in reversed(row):
                                        if cell:
                                            cell_str = str(cell).strip()
                                            amount_match = re.search(r'([\d\s]+[,.][\d]{2})', cell_str)
                                            if amount_match:
                                                amt_str = amount_match.group(1).replace(" ", "").replace(",", ".")
                                                try:
                                                    amt = float(amt_str)
                                                    if 0.01 < amt < 10000:
                                                        candidate_amounts.append(amt)
                                                        break
                                                except ValueError:
                                                    continue

                        # Take the last (bottom) total from tables
                        if candidate_amounts:
                            result["total_amount"] = candidate_amounts[-1]
                            amount_found = True

                    except Exception as e:
                        print(f"Table extraction failed: {e}")

                # Fallback: Look for the last € amount on the page
                # This should be the invoice total in the yellow box
                if not amount_found:
                    # Find all amounts with € symbol
                    all_eur_amounts = re.findall(
                        r"([\d\s]+[,.][\d]{2})\s*€",
                        text
                    )
                    if all_eur_amounts:
                        # Take the last one (invoice total is at the bottom)
                        for amt_str in reversed(all_eur_amounts):
                            amount_str = amt_str.replace(" ", "").replace(",", ".")
                            try:
                                amount = float(amount_str)
                                # FDDQ amounts are typically between 1€ and 500€
                                # Filter out customs values which tend to be larger
                                if 0.01 < amount < 1000:
                                    result["total_amount"] = amount
                                    break
                            except ValueError:
                                continue

                # Extract customs value (Valeur en douane)
                customs_match = re.search(
                    r"[Vv]aleur\s+en\s+douane[:\s]*([\d\s,]+)",
                    text
                )
                if customs_match:
                    val_str = customs_match.group(1).replace(" ", "").replace(",", ".")
                    try:
                        result["customs_value"] = float(val_str)
                    except ValueError:
                        pass

                # Extract shipper info - usually after "Expéditeur" or similar
                shipper_match = re.search(
                    r"[Ee]xp[eé]diteur[:\s]*([^\n]+)",
                    text
                )
                if shipper_match:
                    result["shipper_name"] = shipper_match.group(1).strip()

                # Extract invoice date
                date_match = re.search(
                    r"[Dd]ate\s+(?:de\s+)?facture[:\s]*(\d{2}/\d{2}/\d{4})",
                    text
                )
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

        These documents contain detailed AWB information in tabular format.

        Format typically:
        DATE ORIG AWB DEST PIECES WEIGHT TYPE CHARGES DISCOUNT TOTAL
        Plus additional lines with shipper/consignee info

        Args:
            pdf_path: Path to the OB_/IB_ PDF file

        Returns:
            Dictionary with:
            - sequence_number: SBHR... sequence to match with Antelope invoices
            - account_number: DHL account number
            - invoice_date: Date of the OB
            - due_date: Payment due date
            - total_usd: Total amount in USD
            - awb_entries: List of AWB entry dictionaries
        """
        result = {
            "sequence_number": None,
            "account_number": None,
            "invoice_date": None,
            "due_date": None,
            "total_usd": None,
            "awb_entries": [],
        }
        awb_entries = []
        awb_data_map = {}  # Map AWB -> entry for easy updating

        try:
            with pdfplumber.open(pdf_path) as pdf:
                full_text = ""
                for page in pdf.pages:
                    page_text = page.extract_text() or ""
                    full_text += page_text + "\n"

                # Extract header information
                # Sequence number: SEQUENCE NO: SBHR000009080
                seq_match = re.search(r"SEQUENCE\s*NO[.:]?\s*([A-Z]{4}\d+)", full_text, re.IGNORECASE)
                if seq_match:
                    result["sequence_number"] = seq_match.group(1)

                # Account number: ACCOUNT NO.: 733827170
                acc_match = re.search(r"ACCOUNT\s*NO[.:]?\s*(\d+)", full_text, re.IGNORECASE)
                if acc_match:
                    result["account_number"] = acc_match.group(1)

                # Invoice date: INVOICE DATE: 29/12/2025
                inv_date_match = re.search(r"INVOICE\s*DATE[.:]?\s*(\d{2}/\d{2}/\d{4})", full_text, re.IGNORECASE)
                if inv_date_match:
                    try:
                        result["invoice_date"] = datetime.strptime(inv_date_match.group(1), "%d/%m/%Y")
                    except ValueError:
                        pass

                # Due date: DUE DATE: 13/01/2026
                due_date_match = re.search(r"DUE\s*DATE[.:]?\s*(\d{2}/\d{2}/\d{4})", full_text, re.IGNORECASE)
                if due_date_match:
                    try:
                        result["due_date"] = datetime.strptime(due_date_match.group(1), "%d/%m/%Y")
                    except ValueError:
                        pass

                # Total USD: TOTAL USD 419.43
                total_match = re.search(r"TOTAL\s+USD\s+([\d,]+\.?\d*)", full_text, re.IGNORECASE)
                if total_match:
                    try:
                        result["total_usd"] = float(total_match.group(1).replace(",", ""))
                    except ValueError:
                        pass

                # Pattern for main AWB line
                # Format: DATE ORIG AWB DEST PIECES WEIGHT TYPE CHARGES ...
                # Example: 19/12 SBH 2566927860 ZYP 1 11.00 B 208.95
                # Extended to capture more fields
                awb_line_pattern = re.compile(
                    r"(\d{2}/\d{2})\s+"    # Date (DD/MM)
                    r"([A-Z]{3})\s+"        # Origin (3 letters)
                    r"(\d{10})\s+"          # AWB number (10 digits)
                    r"([A-Z]{3})\s+"        # Destination (3 letters)
                    r"(\d+)\s+"             # Pieces
                    r"([\d.]+)\s+"          # Weight
                    r"([A-Z])\s+"           # Product code (P, D, X, B, etc.)
                    r"([\d.]+)"             # Charges
                )

                # Find all AWB entries
                awb_matches = list(awb_line_pattern.finditer(full_text))

                for match in awb_matches:
                    awb_num = match.group(3)
                    entry = {
                        "date": match.group(1),
                        "origin": match.group(2),
                        "awb_number": awb_num,
                        "destination": match.group(4),
                        "pieces": int(match.group(5)),
                        "weight": float(match.group(6)),
                        "product_code": match.group(7),
                        "freight_charges": float(match.group(8)),
                        "chargeable_weight": None,
                        "volume_weight": None,
                        "dimensions": None,
                        "fuel_surcharge": None,
                        "other_charges": None,
                        "discount": None,
                        "total_amount": None,
                        "service_type": None,
                        "shipper_name": None,
                        "shipper_address": None,
                        "shipper_city": None,
                        "shipper_country": None,
                        "shipper_account": None,
                        "consignee_name": None,
                        "consignee_address": None,
                        "consignee_city": None,
                        "consignee_country": None,
                        "description": None,
                        "reference": None,
                    }
                    awb_entries.append(entry)
                    awb_data_map[awb_num] = entry

                # If no matches with extended pattern, try simpler pattern
                if not awb_entries:
                    simple_pattern = re.compile(
                        r"(\d{2}/\d{2})\s+"  # Date (DD/MM)
                        r"([A-Z]{3})\s+"      # Origin (3 letters)
                        r"(\d{10})\s+"        # AWB number (10 digits)
                        r"([A-Z]{3})\s+"      # Destination (3 letters)
                        r"(\d+)\s+"           # Pieces
                        r"([\d.]+)"           # Weight
                    )
                    for match in simple_pattern.finditer(full_text):
                        awb_num = match.group(3)
                        entry = {
                            "date": match.group(1),
                            "origin": match.group(2),
                            "awb_number": awb_num,
                            "destination": match.group(4),
                            "pieces": int(match.group(5)),
                            "weight": float(match.group(6)),
                            "product_code": None,
                            "freight_charges": None,
                            "chargeable_weight": None,
                            "volume_weight": None,
                            "dimensions": None,
                            "fuel_surcharge": None,
                            "other_charges": None,
                            "discount": None,
                            "total_amount": None,
                            "service_type": None,
                            "shipper_name": None,
                            "shipper_address": None,
                            "shipper_city": None,
                            "shipper_country": None,
                            "shipper_account": None,
                            "consignee_name": None,
                            "consignee_address": None,
                            "consignee_city": None,
                            "consignee_country": None,
                            "description": None,
                            "reference": None,
                        }
                        awb_entries.append(entry)
                        awb_data_map[awb_num] = entry

                # Extract Sub Total lines for amounts
                # Format: Sub Total * AWB PIECES WEIGHT CHARGES DISCOUNT [spaces] TOTAL
                # The TOTAL is the last number on the line

                # Pattern 1: Sub Total * AWBNUMBER ... and capture the LAST decimal on the line
                subtotal_pattern = re.compile(
                    r"Sub\s*Total\s*\*?\s*(\d{10})"  # AWB number
                    r".*?"                            # any characters
                    r"([\d]+\.[\d]{2})\s*$",          # Last decimal number (TOTAL)
                    re.MULTILINE
                )

                for match in subtotal_pattern.finditer(full_text):
                    awb = match.group(1)
                    if awb in awb_data_map:
                        try:
                            awb_data_map[awb]["total_amount"] = float(match.group(2))
                        except ValueError:
                            pass

                # Also try to extract CHARGES and DISCOUNT from Sub Total line
                # Sub Total * AWB PIECES WEIGHT CHARGES DISCOUNT ... TOTAL
                subtotal_detailed = re.compile(
                    r"Sub\s*Total\s*\*?\s*(\d{10})\s+"  # AWB
                    r"(\d+)\s+"                          # Pieces
                    r"([\d.]+)\s+"                       # Weight
                    r"([\d.]+)\s+"                       # Charges
                    r"(-?[\d.]+)"                        # Discount
                )

                for match in subtotal_detailed.finditer(full_text):
                    awb = match.group(1)
                    if awb in awb_data_map:
                        awb_data_map[awb]["chargeable_weight"] = float(match.group(3))
                        # Store charges before discount
                        charges = float(match.group(4))
                        discount = float(match.group(5))
                        awb_data_map[awb]["discount"] = discount
                        # If total wasn't set, calculate it
                        if not awb_data_map[awb]["total_amount"]:
                            awb_data_map[awb]["total_amount"] = charges + discount

                # Pattern 3: Look for AWB followed by amounts in table format
                # DATE ORIG AWB DEST PCS WEIGHT TYPE ... TOTAL
                # Find lines containing AWB and extract last decimal number as total
                for awb, entry in awb_data_map.items():
                    if entry["total_amount"]:
                        continue

                    # Look for line with this AWB and extract amounts
                    awb_line_pattern = re.compile(
                        rf"{awb}[^\n]*?([\d]+\.[\d]{{2}})\s*$",
                        re.MULTILINE
                    )
                    match = awb_line_pattern.search(full_text)
                    if match:
                        try:
                            entry["total_amount"] = float(match.group(1))
                        except ValueError:
                            pass

                # Fallback: Use freight_charges if total_amount still not set
                for awb, entry in awb_data_map.items():
                    if not entry["total_amount"] and entry.get("freight_charges"):
                        entry["total_amount"] = entry["freight_charges"]

                # Extract shipper/consignee info
                # Multiple patterns to catch different formats
                lines = full_text.split("\n")
                current_awb = None
                in_shipper_block = False
                in_consignee_block = False
                shipper_lines = []
                consignee_lines = []

                for i, line in enumerate(lines):
                    line = line.strip()

                    # Check if this line contains an AWB number
                    awb_match = re.search(r"\b(\d{10})\b", line)
                    if awb_match:
                        awb = awb_match.group(1)
                        if awb in awb_data_map:
                            # Save previous shipper/consignee data
                            if current_awb and current_awb in awb_data_map:
                                if shipper_lines:
                                    PdfParser._parse_shipper_block(
                                        awb_data_map[current_awb], shipper_lines
                                    )
                                if consignee_lines:
                                    PdfParser._parse_consignee_block(
                                        awb_data_map[current_awb], consignee_lines
                                    )
                            current_awb = awb
                            shipper_lines = []
                            consignee_lines = []
                            in_shipper_block = False
                            in_consignee_block = False

                    # Detect shipper block
                    if re.search(r"\bSHPR\b", line, re.IGNORECASE):
                        in_shipper_block = True
                        in_consignee_block = False
                        # Extract from same line if present
                        shpr_match = re.search(r"SHPR[:\s]+(.+)", line, re.IGNORECASE)
                        if shpr_match:
                            shipper_lines.append(shpr_match.group(1).strip())
                        continue

                    # Detect consignee block
                    if re.search(r"\bCNEE\b", line, re.IGNORECASE):
                        in_consignee_block = True
                        in_shipper_block = False
                        cnee_match = re.search(r"CNEE[:\s]+(.+)", line, re.IGNORECASE)
                        if cnee_match:
                            consignee_lines.append(cnee_match.group(1).strip())
                        continue

                    # Detect description
                    desc_match = re.search(r"DESC[:\s]+(.+)", line, re.IGNORECASE)
                    if desc_match and current_awb and current_awb in awb_data_map:
                        awb_data_map[current_awb]["description"] = desc_match.group(1).strip()
                        in_shipper_block = False
                        in_consignee_block = False
                        continue

                    # Detect reference
                    ref_match = re.search(r"REF[:\s]+(.+)", line, re.IGNORECASE)
                    if ref_match and current_awb and current_awb in awb_data_map:
                        awb_data_map[current_awb]["reference"] = ref_match.group(1).strip()
                        continue

                    # Detect dimensions
                    dim_match = re.search(r"(\d+)\s*[xX]\s*(\d+)\s*[xX]\s*(\d+)", line)
                    if dim_match and current_awb and current_awb in awb_data_map:
                        awb_data_map[current_awb]["dimensions"] = f"{dim_match.group(1)}x{dim_match.group(2)}x{dim_match.group(3)}"

                    # Collect lines for shipper/consignee
                    if in_shipper_block and line and not line.startswith("Sub Total"):
                        shipper_lines.append(line)
                    elif in_consignee_block and line and not line.startswith("Sub Total"):
                        consignee_lines.append(line)

                # Process last AWB's shipper/consignee
                if current_awb and current_awb in awb_data_map:
                    if shipper_lines:
                        PdfParser._parse_shipper_block(
                            awb_data_map[current_awb], shipper_lines
                        )
                    if consignee_lines:
                        PdfParser._parse_consignee_block(
                            awb_data_map[current_awb], consignee_lines
                        )

                # Try to determine service type from product code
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
                for entry in awb_entries:
                    if entry.get("product_code") and entry["product_code"] in product_to_service:
                        entry["service_type"] = product_to_service[entry["product_code"]]

                # Store AWB entries in result
                result["awb_entries"] = awb_entries

        except Exception as e:
            print(f"Error parsing OB/IB PDF {pdf_path}: {e}")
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
            "sequence_number": None,
            "invoice_date": None,
            "due_date": None,
            "shipment_count": None,
            "total_weight_kg": None,
            "total_weight_lb": None,
            "total_eur": None,
            "exchange_rate": None,
            "charges_breakdown": {},
        }

        try:
            with pdfplumber.open(pdf_path) as pdf:
                if not pdf.pages:
                    return result

                text = ""
                for page in pdf.pages:
                    text += (page.extract_text() or "") + "\n"

                # Invoice number: DHL25-12-202
                inv_match = re.search(r"(DHL\d{2}-\d{2}-\d+)", text)
                if inv_match:
                    result["invoice_number"] = inv_match.group(1)

                # Sequence number: Numéro de séquence DHL : SBHR000009080
                seq_match = re.search(r"[Nn]um[eé]ro\s+de\s+s[eé]quence\s+DHL\s*[:\s]+([A-Z]{4}\d+)", text)
                if seq_match:
                    result["sequence_number"] = seq_match.group(1)

                # Invoice date: Date de la facture : 29/12/2025
                date_match = re.search(r"[Dd]ate\s+de\s+la\s+facture\s*[:\s]+(\d{2}/\d{2}/\d{4})", text)
                if date_match:
                    try:
                        result["invoice_date"] = datetime.strptime(date_match.group(1), "%d/%m/%Y")
                    except ValueError:
                        pass

                # Due date: Date d'échéance : 29/12/2025
                due_match = re.search(r"[Dd]ate\s+d['\u2019]?[eé]ch[eé]ance\s*[:\s]+(\d{2}/\d{2}/\d{4})", text)
                if due_match:
                    try:
                        result["due_date"] = datetime.strptime(due_match.group(1), "%d/%m/%Y")
                    except ValueError:
                        pass

                # Shipment count: - Shipments : 2
                ship_match = re.search(r"-?\s*Shipments?\s*[:\s]+(\d+)", text, re.IGNORECASE)
                if ship_match:
                    result["shipment_count"] = int(ship_match.group(1))

                # Weight in kg: - Kilos : 17,27
                kg_match = re.search(r"-?\s*Kilos?\s*[:\s]+([\d,\.]+)", text, re.IGNORECASE)
                if kg_match:
                    try:
                        result["total_weight_kg"] = float(kg_match.group(1).replace(",", "."))
                    except ValueError:
                        pass

                # Weight in lb: - Pounds : 38
                lb_match = re.search(r"-?\s*Pounds?\s*[:\s]+([\d,\.]+)", text, re.IGNORECASE)
                if lb_match:
                    try:
                        result["total_weight_lb"] = float(lb_match.group(1).replace(",", "."))
                    except ValueError:
                        pass

                # Exchange rate: Taux EUR/USD de 1,1423
                rate_match = re.search(r"[Tt]aux\s+EUR/USD\s+(?:de\s+)?([\d,\.]+)", text)
                if rate_match:
                    try:
                        result["exchange_rate"] = float(rate_match.group(1).replace(",", "."))
                    except ValueError:
                        pass

                # Total EUR: Total 367,17 € (in yellow box at bottom)
                # Use findall and take the LAST match to get the invoice total, not a subtotal
                total_matches = re.findall(r"[Tt]otal\s+([\d\s,\.]+)\s*€", text)
                if total_matches:
                    # Take the LAST total (the invoice total in the yellow box)
                    for amount_str in reversed(total_matches):
                        try:
                            amount = float(amount_str.replace(" ", "").replace(",", "."))
                            # Sanity check: invoice total should be reasonable (not a tiny subtotal)
                            if amount > 0:
                                result["total_eur"] = amount
                                break
                        except ValueError:
                            continue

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
                        try:
                            result["charges_breakdown"][key] = float(match.group(1).replace(",", "."))
                        except ValueError:
                            pass

        except Exception as e:
            print(f"Error parsing Antelope invoice {pdf_path}: {e}")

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
