"""PDF parsing utilities for extracting AWB data from DHL documents."""
import re
from datetime import datetime
from pathlib import Path
from typing import Optional
import pdfplumber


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

                # Extract total amount from table (typically in yellow box)
                # First try table extraction as FDDQ invoices have amounts in tables
                amount_found = False

                try:
                    # Extract tables from the page
                    tables = pdf.pages[0].extract_tables()
                    for table in tables:
                        for row in table:
                            if not row:
                                continue
                            # Look for row containing "Total"
                            row_text = ' '.join([str(cell) if cell else '' for cell in row])
                            if 'total' in row_text.lower():
                                # Find the amount in this row (last cell with a number usually)
                                for cell in reversed(row):
                                    if cell:
                                        cell_str = str(cell).strip()
                                        # Try to parse as amount
                                        amount_match = re.search(r'([\d\s]+[,.][\d]{2})', cell_str)
                                        if amount_match:
                                            amount_str = amount_match.group(1).replace(" ", "").replace(",", ".")
                                            try:
                                                amount = float(amount_str)
                                                if 0.01 < amount < 10000:
                                                    result["total_amount"] = amount
                                                    amount_found = True
                                                    break
                                            except ValueError:
                                                continue
                                if amount_found:
                                    break
                        if amount_found:
                            break
                except Exception as e:
                    print(f"Table extraction failed: {e}")

                # Fallback to text patterns if table extraction didn't work
                if not amount_found:
                    total_match = None

                    # Pattern 1: "Total : X,XX €" or "Total: X,XX €"
                    total_match = re.search(
                        r"Total\s*[:\s]*([\d\s]+[,.][\d]{2})\s*€",
                        text,
                        re.IGNORECASE
                    )

                    # Pattern 2: "Total TTC" followed by amount
                    if not total_match:
                        total_match = re.search(
                            r"Total\s+TTC\s*[:\s]*([\d\s]+[,.][\d]{2})",
                            text,
                            re.IGNORECASE
                        )

                    # Pattern 3: Amount at end of line after "Total"
                    if not total_match:
                        total_match = re.search(
                            r"Total[^\d]*([\d]+[,.][\d]{2})\s*$",
                            text,
                            re.IGNORECASE | re.MULTILINE
                        )

                    # Pattern 4: Just look for € amount near "Total"
                    if not total_match:
                        total_match = re.search(
                            r"([\d]+[,.][\d]{2})\s*€\s*$",
                            text,
                            re.MULTILINE
                        )

                    if total_match:
                        amount_str = total_match.group(1).replace(" ", "").replace(",", ".")
                        try:
                            amount = float(amount_str)
                            # Sanity check: FDDQ amounts are typically between 1€ and 500€
                            # AWB numbers are 10-digit (billions), so filter those out
                            if 0.01 < amount < 10000:
                                result["total_amount"] = amount
                        except ValueError:
                            pass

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
    def parse_ob_ib(pdf_path: str) -> list[dict]:
        """
        Parse an OB_ or IB_ shipment document PDF.

        These documents contain detailed AWB information in tabular format.

        Format typically:
        DATE ORIG AWB DEST PIECES WEIGHT TYPE CHARGES DISCOUNT TOTAL
        Plus additional lines with shipper/consignee info

        Args:
            pdf_path: Path to the OB_/IB_ PDF file

        Returns:
            List of AWB entry dictionaries
        """
        awb_entries = []
        awb_data_map = {}  # Map AWB -> entry for easy updating

        try:
            with pdfplumber.open(pdf_path) as pdf:
                full_text = ""
                for page in pdf.pages:
                    page_text = page.extract_text() or ""
                    full_text += page_text + "\n"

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
                # Try multiple patterns to handle different OB formats

                # Pattern 1: Sub Total * AWBNUMBER PIECES WEIGHT CHARGES DISCOUNT TOTAL
                subtotal_pattern1 = re.compile(
                    r"Sub\s+Total\s+\*\s+(\d{10})\s+"  # AWB
                    r"(\d+)\s+"                         # Pieces
                    r"([\d.]+)\s+"                      # Weight (chargeable)
                    r"([\d.]+)\s+"                      # Charges
                    r"(-?[\d.]+)\s+"                    # Discount
                    r"([\d.]+)"                         # Total
                )

                for match in subtotal_pattern1.finditer(full_text):
                    awb = match.group(1)
                    if awb in awb_data_map:
                        awb_data_map[awb]["chargeable_weight"] = float(match.group(3))
                        awb_data_map[awb]["discount"] = float(match.group(5))
                        awb_data_map[awb]["total_amount"] = float(match.group(6))

                # Pattern 2: Sub Total * AWBNUMBER followed by numbers on same line
                subtotal_pattern2 = re.compile(
                    r"Sub\s*Total\s*\*?\s*(\d{10})[^\n]*([\d]+\.[\d]{2})\s*$",
                    re.MULTILINE
                )

                for match in subtotal_pattern2.finditer(full_text):
                    awb = match.group(1)
                    if awb in awb_data_map and not awb_data_map[awb]["total_amount"]:
                        try:
                            awb_data_map[awb]["total_amount"] = float(match.group(2))
                        except ValueError:
                            pass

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

        except Exception as e:
            print(f"Error parsing OB/IB PDF {pdf_path}: {e}")
            import traceback
            traceback.print_exc()

        return awb_entries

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
