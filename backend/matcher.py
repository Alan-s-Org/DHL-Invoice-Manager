"""Matching logic for linking FRET and FDDQ invoices via AWB numbers."""
from datetime import datetime
from sqlalchemy.orm import Session
from sqlalchemy import func

from .models import (
    FretInvoice, FretDocument, AwbEntry,
    FddqInvoice, InvoiceMatch, SyncLog, PaymentProof
)
from .pdf_parser import PdfParser
from .validators import smart_parse_date


class InvoiceMatcher:
    """Service for matching FRET and FDDQ invoices."""

    def __init__(self, db: Session):
        self.db = db

    def run_matching(self) -> dict:
        """
        Run the complete matching process.

        Algorithm:
        1. Get all AWB numbers from parsed FRET documents
        2. Get all FDDQ invoices with AWB numbers
        3. Match FDDQ to FRET via common AWB
        4. Create InvoiceMatch records

        Returns:
            Statistics about the matching process
        """
        stats = {
            "total_awbs_in_fret": 0,
            "total_fddq_with_awb": 0,
            "new_matches_created": 0,
            "existing_matches": 0,
            "orphan_fddq": 0
        }

        # Get all AWB entries from FRET documents, grouped by AWB number
        awb_to_fret = {}
        awb_entries = self.db.query(AwbEntry).all()

        for entry in awb_entries:
            if entry.awb_number:
                # Get the FRET invoice ID through the document
                doc = entry.fret_document
                if doc and doc.fret_invoice_id:
                    if entry.awb_number not in awb_to_fret:
                        awb_to_fret[entry.awb_number] = set()
                    awb_to_fret[entry.awb_number].add(doc.fret_invoice_id)

        stats["total_awbs_in_fret"] = len(awb_to_fret)

        # Get all FDDQ invoices with AWB numbers
        fddq_invoices = self.db.query(FddqInvoice).filter(
            FddqInvoice.awb_number.isnot(None)
        ).all()

        stats["total_fddq_with_awb"] = len(fddq_invoices)

        # Match each FDDQ to FRET invoices
        for fddq in fddq_invoices:
            if fddq.awb_number in awb_to_fret:
                fret_ids = awb_to_fret[fddq.awb_number]

                for fret_id in fret_ids:
                    # Check if match already exists
                    existing = self.db.query(InvoiceMatch).filter(
                        InvoiceMatch.fret_invoice_id == fret_id,
                        InvoiceMatch.fddq_invoice_id == fddq.id
                    ).first()

                    if existing:
                        stats["existing_matches"] += 1
                    else:
                        # Create new match
                        match = InvoiceMatch(
                            fret_invoice_id=fret_id,
                            fddq_invoice_id=fddq.id,
                            awb_number=fddq.awb_number
                        )
                        self.db.add(match)
                        stats["new_matches_created"] += 1
            else:
                stats["orphan_fddq"] += 1

        self.db.commit()
        return stats

    def parse_and_store_document(self, document: FretDocument) -> int:
        """
        Parse a FRET document (OB/IB) and store extracted AWB entries.

        Args:
            document: FretDocument to parse

        Returns:
            Number of AWB entries extracted
        """
        if not document.pdf_path:
            return 0

        # Parse the PDF - now returns dict with header info and awb_entries
        result = PdfParser.parse_ob_ib(document.pdf_path)

        # Store OB header information on the document
        if result.get("sequence_number"):
            document.sequence_number = result["sequence_number"]
        if result.get("account_number"):
            document.account_number = result["account_number"]
        if result.get("total_usd"):
            document.total_usd = result["total_usd"]

        # Get exchange rate from linked FretInvoice for EUR conversion
        exchange_rate = None
        if document.fret_invoice:
            exchange_rate = float(document.fret_invoice.exchange_rate) if document.fret_invoice.exchange_rate else None

        # Store each AWB entry
        count = 0
        awb_data = result.get("awb_entries", [])
        for data in awb_data:
            # Check if AWB already exists for this document
            existing = self.db.query(AwbEntry).filter(
                AwbEntry.fret_document_id == document.id,
                AwbEntry.awb_number == data["awb_number"]
            ).first()

            if existing:
                # Update existing entry with new data
                if data.get("shipper_name"):
                    existing.shipper_name = data["shipper_name"]
                if data.get("shipper_address"):
                    existing.shipper_address = data["shipper_address"]
                if data.get("shipper_city"):
                    existing.shipper_city = data["shipper_city"]
                if data.get("shipper_country"):
                    existing.shipper_country = data["shipper_country"]
                if data.get("consignee_name"):
                    existing.consignee_name = data["consignee_name"]
                if data.get("consignee_address"):
                    existing.consignee_address = data["consignee_address"]
                if data.get("consignee_city"):
                    existing.consignee_city = data["consignee_city"]
                if data.get("consignee_country"):
                    existing.consignee_country = data["consignee_country"]
                if data.get("description"):
                    existing.description = data["description"]
                if data.get("reference"):
                    existing.reference = data["reference"]
                if data.get("service_type"):
                    existing.service_type = data["service_type"]
                if data.get("product_code"):
                    existing.product_code = data["product_code"]
                continue

            # Parse date (DD/MM format with intelligent year selection)
            # Uses invoice date as reference when available for accurate year
            reference_date = document.fret_invoice.invoice_date if document.fret_invoice else None
            shipment_date = smart_parse_date(data.get("date", ""), reference_date)

            # Calculate EUR amount if we have exchange rate and USD amount
            total_amount_eur = None
            total_amount_usd = data.get("total_amount")
            if total_amount_usd and exchange_rate:
                total_amount_eur = round(total_amount_usd / exchange_rate, 2)

            entry = AwbEntry(
                fret_document_id=document.id,
                awb_number=data["awb_number"],
                shipment_date=shipment_date,
                origin=data.get("origin"),
                destination=data.get("destination"),
                pieces=data.get("pieces"),
                weight=data.get("weight"),
                chargeable_weight=data.get("chargeable_weight"),
                volume_weight=data.get("volume_weight"),
                dimensions=data.get("dimensions"),
                total_amount=total_amount_usd,
                total_amount_eur=total_amount_eur,
                freight_charges=data.get("freight_charges"),
                fuel_surcharge=data.get("fuel_surcharge"),
                other_charges=data.get("other_charges"),
                discount=data.get("discount"),
                currency="USD",
                service_type=data.get("service_type"),
                product_code=data.get("product_code"),
                shipper_name=data.get("shipper_name"),
                shipper_address=data.get("shipper_address"),
                shipper_city=data.get("shipper_city"),
                shipper_country=data.get("shipper_country"),
                shipper_account=data.get("shipper_account"),
                consignee_name=data.get("consignee_name"),
                consignee_address=data.get("consignee_address"),
                consignee_city=data.get("consignee_city"),
                consignee_country=data.get("consignee_country"),
                description=data.get("description"),
                reference=data.get("reference"),
            )
            self.db.add(entry)
            count += 1

        # Mark document as parsed
        document.parsed = True
        self.db.commit()

        return count

    def store_ob_awb_entries(self, document: FretDocument, parsed_data: dict) -> int:
        """
        Store AWB entries from pre-parsed OB data (for fast parallel sync).

        Args:
            document: FretDocument to store entries for
            parsed_data: Already parsed OB data from parallel_parser

        Returns:
            Number of AWB entries stored
        """
        # Store OB header information on the document
        if parsed_data.get("sequence_number"):
            document.sequence_number = parsed_data["sequence_number"]
        if parsed_data.get("account_number"):
            document.account_number = parsed_data["account_number"]
        if parsed_data.get("total_usd"):
            document.total_usd = parsed_data["total_usd"]

        # Get exchange rate from linked FretInvoice for EUR conversion
        exchange_rate = None
        if document.fret_invoice:
            exchange_rate = float(document.fret_invoice.exchange_rate) if document.fret_invoice.exchange_rate else None

        # Store each AWB entry
        count = 0
        awb_data = parsed_data.get("awb_entries", [])
        for data in awb_data:
            # Check if AWB already exists for this document
            existing = self.db.query(AwbEntry).filter(
                AwbEntry.fret_document_id == document.id,
                AwbEntry.awb_number == data["awb_number"]
            ).first()

            if existing:
                # Update existing entry with address data if available
                # This ensures addresses are preserved even after container restarts
                if data.get("shipper_name"):
                    existing.shipper_name = data["shipper_name"]
                if data.get("shipper_address"):
                    existing.shipper_address = data["shipper_address"]
                if data.get("shipper_city"):
                    existing.shipper_city = data["shipper_city"]
                if data.get("shipper_country"):
                    existing.shipper_country = data["shipper_country"]
                if data.get("consignee_name"):
                    existing.consignee_name = data["consignee_name"]
                if data.get("consignee_address"):
                    existing.consignee_address = data["consignee_address"]
                if data.get("consignee_city"):
                    existing.consignee_city = data["consignee_city"]
                if data.get("consignee_country"):
                    existing.consignee_country = data["consignee_country"]
                if data.get("description"):
                    existing.description = data["description"]
                if data.get("reference"):
                    existing.reference = data["reference"]
                if data.get("service_type"):
                    existing.service_type = data["service_type"]
                if data.get("product_code"):
                    existing.product_code = data["product_code"]
                continue

            # Parse date (DD/MM format with intelligent year selection)
            # Uses invoice date as reference when available for accurate year
            reference_date = document.fret_invoice.invoice_date if document.fret_invoice else None
            shipment_date = smart_parse_date(data.get("date", ""), reference_date)

            # Calculate EUR amount if we have exchange rate and USD amount
            total_amount_eur = None
            total_amount_usd = data.get("total_amount")
            if total_amount_usd and exchange_rate:
                total_amount_eur = round(total_amount_usd / exchange_rate, 2)

            entry = AwbEntry(
                fret_document_id=document.id,
                awb_number=data["awb_number"],
                shipment_date=shipment_date,
                origin=data.get("origin"),
                destination=data.get("destination"),
                pieces=data.get("pieces"),
                weight=data.get("weight"),
                chargeable_weight=data.get("chargeable_weight"),
                total_amount=total_amount_usd,
                total_amount_eur=total_amount_eur,
                freight_charges=data.get("freight_charges"),
                discount=data.get("discount"),
                currency="USD",
                service_type=data.get("service_type"),
                product_code=data.get("product_code"),
                shipper_name=data.get("shipper_name"),
                shipper_address=data.get("shipper_address"),
                shipper_city=data.get("shipper_city"),
                shipper_country=data.get("shipper_country"),
                consignee_name=data.get("consignee_name"),
                consignee_address=data.get("consignee_address"),
                consignee_city=data.get("consignee_city"),
                consignee_country=data.get("consignee_country"),
                description=data.get("description"),
                reference=data.get("reference"),
            )
            self.db.add(entry)
            count += 1

        return count

    def update_fddq_awb(self, fddq: FddqInvoice, force_amount: bool = False) -> bool:
        """
        Parse FDDQ PDF to extract and update AWB number and other data.

        Args:
            fddq: FddqInvoice to update
            force_amount: If True, always update the amount from PDF

        Returns:
            True if AWB was found and updated
        """
        if not fddq.pdf_path:
            return False

        data = PdfParser.parse_fddq(fddq.pdf_path)

        if data.get("awb_number"):
            fddq.awb_number = data["awb_number"]

        if data.get("ddq_reference"):
            fddq.ddq_reference = data["ddq_reference"]

        if data.get("customs_value"):
            fddq.customs_value = data["customs_value"]

        if data.get("shipper_name"):
            fddq.shipper_name = data["shipper_name"]
        if data.get("shipper_address"):
            fddq.shipper_address = data["shipper_address"]
        if data.get("consignee_name"):
            fddq.consignee_name = data["consignee_name"]
        if data.get("consignee_address"):
            fddq.consignee_address = data["consignee_address"]

        # Update amount from PDF
        if data.get("total_amount"):
            current_amount = float(fddq.amount) if fddq.amount else 0
            new_amount = data["total_amount"]

            # Replace if: forced, no current amount, or current looks like an AWB (too large)
            if force_amount or current_amount == 0 or current_amount > 10000:
                fddq.amount = new_amount

        self.db.commit()
        return fddq.awb_number is not None

    def get_matching_stats(self) -> dict:
        """
        Get statistics about invoice matching.

        Returns:
            Dictionary with matching statistics
        """
        total_fret = self.db.query(FretInvoice).count()
        total_fddq = self.db.query(FddqInvoice).count()

        # FDDQ with matches
        matched_fddq = self.db.query(FddqInvoice).join(
            InvoiceMatch, InvoiceMatch.fddq_invoice_id == FddqInvoice.id
        ).distinct().count()

        # FDDQ marked as standalone (DDQ seule, sans FRET attendu)
        standalone_fddq = self.db.query(FddqInvoice).filter(
            FddqInvoice.standalone == True
        ).count()

        # FDDQ without matches (orphans) - excluding standalone
        unmatched_fddq = total_fddq - matched_fddq - standalone_fddq

        # Total amounts - subtract credit notes (avoirs/RDHL) from FRET total
        fret_regular_amount = self.db.query(func.sum(FretInvoice.amount)).filter(
            ~FretInvoice.invoice_number.like("RDHL%")
        ).scalar() or 0
        fret_credit_notes_amount = self.db.query(func.sum(FretInvoice.amount)).filter(
            FretInvoice.invoice_number.like("RDHL%")
        ).scalar() or 0
        fret_amount = float(fret_regular_amount) - float(fret_credit_notes_amount)
        fddq_amount = self.db.query(func.sum(FddqInvoice.amount)).scalar() or 0

        # Count credit notes separately
        fret_credit_notes_count = self.db.query(FretInvoice).filter(
            FretInvoice.invoice_number.like("RDHL%")
        ).count()

        # Total AWBs extracted
        total_awbs = self.db.query(AwbEntry).count()

        # Last sync
        last_sync = self.db.query(SyncLog).order_by(
            SyncLog.completed_at.desc()
        ).first()

        return {
            "total_fret": total_fret - fret_credit_notes_count,  # Exclude credit notes from count
            "total_fddq": total_fddq,
            "matched_fddq": matched_fddq,
            "standalone_fddq": standalone_fddq,
            "unmatched_fddq": unmatched_fddq,
            "total_fret_amount": fret_amount,
            "total_fddq_amount": float(fddq_amount),
            "fret_credit_notes_count": fret_credit_notes_count,
            "fret_credit_notes_amount": float(fret_credit_notes_amount),
            "total_awbs": total_awbs,
            "last_sync": (last_sync.completed_at.isoformat() + "Z") if last_sync and last_sync.completed_at else None
        }

    def get_fret_with_matches(self, fret_id: int) -> dict:
        """
        Get a FRET invoice with all its matched FDDQ invoices.

        Args:
            fret_id: FRET invoice ID

        Returns:
            Dictionary with FRET invoice and matched FDDQ details
        """
        fret = self.db.query(FretInvoice).filter(
            FretInvoice.id == fret_id
        ).first()

        if not fret:
            return None

        # Get all AWB entries from this FRET's documents
        awb_entries = []
        for doc in fret.documents:
            for entry in doc.awb_entries:
                awb_entries.append({
                    "id": entry.id,
                    "awb_number": entry.awb_number,
                    "date": entry.shipment_date.isoformat() if entry.shipment_date else None,
                    "origin": entry.origin,
                    "destination": entry.destination,
                    "pieces": entry.pieces,
                    "weight": float(entry.weight) if entry.weight else None,
                    "chargeable_weight": float(entry.chargeable_weight) if entry.chargeable_weight else None,
                    "dimensions": entry.dimensions,
                    "product_code": entry.product_code,
                    "service_type": entry.service_type,
                    "freight_charges": float(entry.freight_charges) if entry.freight_charges else None,
                    "discount": float(entry.discount) if entry.discount else None,
                    "total": float(entry.total_amount) if entry.total_amount else None,
                    "currency": entry.currency,
                    "shipper": {
                        "name": entry.shipper_name,
                        "address": entry.shipper_address,
                        "city": entry.shipper_city,
                        "country": entry.shipper_country,
                    },
                    "consignee": {
                        "name": entry.consignee_name,
                        "address": entry.consignee_address,
                        "city": entry.consignee_city,
                        "country": entry.consignee_country,
                    },
                    "description": entry.description,
                    "reference": entry.reference,
                    "document_type": doc.document_type
                })

        # Get matched FDDQ invoices
        matched_fddq = []
        for match in fret.matches:
            fddq = match.fddq_invoice
            matched_fddq.append({
                "id": fddq.id,
                "invoice_number": fddq.invoice_number,
                "awb_number": fddq.awb_number,
                "amount": float(fddq.amount) if fddq.amount else None,
                "invoice_date": fddq.invoice_date.isoformat() if fddq.invoice_date else None,
                "status": fddq.status,
                "ddq_reference": fddq.ddq_reference
            })

        # Get payment proofs
        payment_proofs = self.db.query(PaymentProof).filter(
            PaymentProof.invoice_type == "fret",
            PaymentProof.invoice_id == fret.id
        ).all()

        return {
            "invoice": {
                "id": fret.id,
                "invoice_number": fret.invoice_number,
                "sequence_number": fret.sequence_number,
                "invoice_date": fret.invoice_date.isoformat() if fret.invoice_date else None,
                "due_date": fret.due_date.isoformat() if fret.due_date else None,
                "amount": float(fret.amount) if fret.amount else None,
                "exchange_rate": float(fret.exchange_rate) if fret.exchange_rate else None,
                "status": fret.status,
                "odoo_id": fret.odoo_id,
                "access_token": fret.access_token
            },
            "documents": [
                {
                    "id": doc.id,
                    "name": doc.document_name,
                    "type": doc.document_type,
                    "awb_count": len(doc.awb_entries)
                }
                for doc in fret.documents
            ],
            "awb_entries": awb_entries,
            "matched_fddq": matched_fddq,
            "total_fddq_amount": sum(f["amount"] or 0 for f in matched_fddq),
            "payment_proofs": [
                {
                    "id": proof.id,
                    "filename": proof.filename,
                    "file_type": proof.file_type,
                    "uploaded_at": proof.uploaded_at.isoformat() if proof.uploaded_at else None
                }
                for proof in payment_proofs
            ]
        }

    def get_orphan_fddq(self, include_standalone: bool = False) -> list[dict]:
        """
        Get all FDDQ invoices without matching FRET invoices.

        Args:
            include_standalone: If False, excludes FDDQ marked as standalone (DDQ seule)

        Returns:
            List of orphan FDDQ invoice dictionaries
        """
        # Subquery to get FDDQ IDs that have matches
        matched_ids = self.db.query(InvoiceMatch.fddq_invoice_id).distinct()

        # Get FDDQ that are not in matched_ids
        query = self.db.query(FddqInvoice).filter(
            FddqInvoice.id.notin_(matched_ids)
        )

        # Exclude standalone FDDQ unless specifically requested
        if not include_standalone:
            query = query.filter(
                (FddqInvoice.standalone == False) | (FddqInvoice.standalone.is_(None))
            )

        orphans = query.all()

        return [
            {
                "id": fddq.id,
                "invoice_number": fddq.invoice_number,
                "awb_number": fddq.awb_number,
                "amount": float(fddq.amount) if fddq.amount else None,
                "invoice_date": fddq.invoice_date.isoformat() if fddq.invoice_date else None,
                "status": fddq.status,
                "shipper_name": fddq.shipper_name,
                "shipper_address": fddq.shipper_address,
                "standalone": fddq.standalone or False
            }
            for fddq in orphans
        ]
