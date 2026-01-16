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

                # Extract total amount (Total followed by amount in EUR)
                total_match = re.search(
                    r"Total\s*[:\s]*([\d\s,]+)\s*€",
                    text,
                    re.IGNORECASE
                )
                if total_match:
                    amount_str = total_match.group(1).replace(" ", "").replace(",", ".")
                    try:
                        result["total_amount"] = float(amount_str)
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

        try:
            with pdfplumber.open(pdf_path) as pdf:
                full_text = ""
                for page in pdf.pages:
                    page_text = page.extract_text() or ""
                    full_text += page_text + "\n"

                # Pattern for main AWB line
                # Format: DATE ORIG AWB DEST PIECES WEIGHT TYPE CHARGES ...
                # Example: 19/12 SBH 2566927860 ZYP 1 11.00 B 208.95
                awb_line_pattern = re.compile(
                    r"(\d{2}/\d{2})\s+"  # Date (DD/MM)
                    r"([A-Z]{3})\s+"      # Origin (3 letters)
                    r"(\d{10})\s+"        # AWB number (10 digits)
                    r"([A-Z]{3})\s+"      # Destination (3 letters)
                    r"(\d+)\s+"           # Pieces
                    r"([\d.]+)"           # Weight
                )

                # Find all AWB entries
                awb_matches = list(awb_line_pattern.finditer(full_text))

                for match in awb_matches:
                    entry = {
                        "date": match.group(1),
                        "origin": match.group(2),
                        "awb_number": match.group(3),
                        "destination": match.group(4),
                        "pieces": int(match.group(5)),
                        "weight": float(match.group(6)),
                        "total_amount": None,
                        "shipper_name": None,
                        "shipper_address": None,
                        "consignee_name": None,
                        "consignee_address": None,
                    }
                    awb_entries.append(entry)

                # Extract Sub Total lines for amounts
                # Format: Sub Total * AWBNUMBER PIECES WEIGHT CHARGES DISCOUNT TOTAL
                subtotal_pattern = re.compile(
                    r"Sub\s+Total\s+\*\s+(\d{10})\s+"  # AWB
                    r"\d+\s+"                          # Pieces
                    r"[\d.]+\s+"                       # Weight
                    r"[\d.]+\s+"                       # Charges
                    r"-?[\d.]+\s+"                     # Discount
                    r"([\d.]+)"                        # Total
                )

                for match in subtotal_pattern.finditer(full_text):
                    awb = match.group(1)
                    total = float(match.group(2))
                    # Find and update the matching entry
                    for entry in awb_entries:
                        if entry["awb_number"] == awb:
                            entry["total_amount"] = total
                            break

                # Try to extract shipper/consignee info
                # Pattern: SHPR: Name / Company followed by address on next line
                shipper_pattern = re.compile(
                    r"SHPR[:\s]+([^\n]+?)\s*/\s*([^\n]+)",
                    re.IGNORECASE
                )
                consignee_pattern = re.compile(
                    r"CNEE[:\s]+([^\n]+)",
                    re.IGNORECASE
                )

                # This is a simplified extraction - real documents may need more complex parsing
                # Associate with nearest AWB
                lines = full_text.split("\n")
                current_awb_idx = -1

                for i, line in enumerate(lines):
                    # Check if this line contains an AWB
                    awb_in_line = re.search(r"\b(\d{10})\b", line)
                    if awb_in_line:
                        awb = awb_in_line.group(1)
                        for idx, entry in enumerate(awb_entries):
                            if entry["awb_number"] == awb:
                                current_awb_idx = idx
                                break

                    # Look for shipper info
                    if current_awb_idx >= 0:
                        shipper_match = shipper_pattern.search(line)
                        if shipper_match:
                            awb_entries[current_awb_idx]["shipper_name"] = \
                                shipper_match.group(1).strip()

                        consignee_match = consignee_pattern.search(line)
                        if consignee_match:
                            awb_entries[current_awb_idx]["consignee_name"] = \
                                consignee_match.group(1).strip()

        except Exception as e:
            print(f"Error parsing OB/IB PDF {pdf_path}: {e}")

        return awb_entries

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
