"""Migration script to convert existing data to new AWB-centric Shipment model."""
import asyncio
from decimal import Decimal
from sqlalchemy.orm import Session
from ..database import SessionLocal, engine, Base
from ..models import (
    FretInvoice, FretDocument, AwbEntry, FddqInvoice,
    Shipment, ShipmentCost
)
from ..exchange_rate import get_usd_eur_rate, usd_to_eur

# Keywords that identify "my" addresses (SBH business)
MY_ADDRESS_KEYWORDS = ["SAS SEAM", "LAURENT EFFEL", "SEAM BOUTIQUE", "SEAM-BOUTIQUE"]


def determine_shipment_direction(origin: str, destination: str,
                                  shipper_name: str = None, shipper_address: str = None,
                                  consignee_name: str = None, consignee_address: str = None) -> str:
    """Determine shipment direction based on origin/destination codes and address content."""
    if origin and origin.upper() == 'SBH':
        return 'outgoing'
    if destination and destination.upper() == 'SBH':
        return 'incoming'

    def contains_my_address(name: str, address: str) -> bool:
        text = f"{name or ''} {address or ''}".upper()
        return any(kw.upper() in text for kw in MY_ADDRESS_KEYWORDS)

    if contains_my_address(shipper_name, shipper_address):
        return 'outgoing'
    if contains_my_address(consignee_name, consignee_address):
        return 'incoming'

    return 'unknown'


def migrate_existing_data():
    """
    Migrate existing data to AWB-centric Shipment model.
    This creates Shipments from existing AWB entries and FDDQ invoices.
    Can be run multiple times safely (idempotent).
    """
    # Ensure tables exist
    Base.metadata.create_all(bind=engine)

    db = SessionLocal()

    try:
        print("Starting migration to AWB-centric model...")

        # Get exchange rate
        try:
            exchange_rate = asyncio.run(get_usd_eur_rate())
        except Exception:
            exchange_rate = 0.92  # Default fallback
        print(f"Using exchange rate: {exchange_rate}")

        # Collect all unique AWB numbers
        awb_from_entries = db.query(AwbEntry.awb_number).distinct().all()
        awb_from_fddq = db.query(FddqInvoice.awb_number).filter(
            FddqInvoice.awb_number.isnot(None)
        ).distinct().all()

        all_awbs = set()
        for (awb,) in awb_from_entries:
            if awb:
                all_awbs.add(awb)
        for (awb,) in awb_from_fddq:
            if awb:
                all_awbs.add(awb)

        print(f"Found {len(all_awbs)} unique AWB numbers to process")

        shipments_created = 0
        shipments_updated = 0
        costs_created = 0

        for awb_number in all_awbs:
            # Check if shipment already exists
            shipment = db.query(Shipment).filter(Shipment.awb_number == awb_number).first()

            if not shipment:
                shipment = Shipment(awb_number=awb_number)
                db.add(shipment)
                db.flush()
                shipments_created += 1
            else:
                shipments_updated += 1

            # Get AWB entry details
            awb_entry = db.query(AwbEntry).filter(AwbEntry.awb_number == awb_number).first()

            if awb_entry:
                # Update shipment details from AWB entry
                shipment.shipment_date = awb_entry.shipment_date
                shipment.origin = awb_entry.origin
                shipment.destination = awb_entry.destination
                # Calculate direction based on origin/destination and address content
                shipment.direction = determine_shipment_direction(
                    awb_entry.origin, awb_entry.destination,
                    awb_entry.shipper_name, awb_entry.shipper_address,
                    awb_entry.consignee_name, awb_entry.consignee_address
                )
                # Only update address fields if they have values (preserve existing data)
                if awb_entry.shipper_name:
                    shipment.shipper_name = awb_entry.shipper_name
                if awb_entry.shipper_address:
                    shipment.shipper_address = awb_entry.shipper_address
                if awb_entry.shipper_city:
                    shipment.shipper_city = awb_entry.shipper_city
                if awb_entry.shipper_country:
                    shipment.shipper_country = awb_entry.shipper_country
                if awb_entry.consignee_name:
                    shipment.consignee_name = awb_entry.consignee_name
                if awb_entry.consignee_address:
                    shipment.consignee_address = awb_entry.consignee_address
                if awb_entry.consignee_city:
                    shipment.consignee_city = awb_entry.consignee_city
                if awb_entry.consignee_country:
                    shipment.consignee_country = awb_entry.consignee_country
                shipment.pieces = awb_entry.pieces
                shipment.weight_kg = awb_entry.weight
                shipment.service_type = awb_entry.service_type
                shipment.description = awb_entry.description

            # Process FRET costs from AWB entries
            awb_entries = db.query(AwbEntry).filter(AwbEntry.awb_number == awb_number).all()
            total_fret_usd = Decimal('0')
            fret_status = "unpaid"

            for entry in awb_entries:
                if entry.total_amount:
                    total_fret_usd += Decimal(str(entry.total_amount or 0))

                if entry.fret_document and entry.fret_document.fret_invoice:
                    fret_inv = entry.fret_document.fret_invoice

                    # Check if cost already exists
                    existing = db.query(ShipmentCost).filter(
                        ShipmentCost.shipment_id == shipment.id,
                        ShipmentCost.cost_type == "fret",
                        ShipmentCost.invoice_number == fret_inv.invoice_number
                    ).first()

                    if not existing:
                        amount_usd = float(entry.total_amount or 0)
                        amount_eur = usd_to_eur(amount_usd, exchange_rate)

                        cost = ShipmentCost(
                            shipment_id=shipment.id,
                            cost_type="fret",
                            invoice_number=fret_inv.invoice_number,
                            invoice_date=fret_inv.invoice_date,
                            due_date=fret_inv.due_date,
                            amount=amount_usd,
                            currency="USD",
                            amount_eur=amount_eur,
                            exchange_rate=exchange_rate,
                            status=fret_inv.status or "unpaid",
                            pdf_path=fret_inv.pdf_path,
                            source_document=entry.fret_document.document_name,
                            odoo_id=fret_inv.odoo_id
                        )
                        db.add(cost)
                        costs_created += 1

                    if fret_inv.status == "paid":
                        fret_status = "paid"

            total_fret_eur = usd_to_eur(float(total_fret_usd), exchange_rate)

            # Process FDDQ cost
            fddq = db.query(FddqInvoice).filter(FddqInvoice.awb_number == awb_number).first()
            total_fddq_eur = Decimal('0')
            fddq_status = "unpaid"

            if fddq:
                total_fddq_eur = Decimal(str(fddq.amount or 0))
                fddq_status = fddq.status or "unpaid"

                # Check if FDDQ cost exists
                existing = db.query(ShipmentCost).filter(
                    ShipmentCost.shipment_id == shipment.id,
                    ShipmentCost.cost_type == "fddq",
                    ShipmentCost.invoice_number == fddq.invoice_number
                ).first()

                if not existing:
                    cost = ShipmentCost(
                        shipment_id=shipment.id,
                        cost_type="fddq",
                        invoice_number=fddq.invoice_number,
                        invoice_date=fddq.invoice_date,
                        due_date=fddq.due_date,
                        amount=fddq.amount,
                        currency="EUR",
                        amount_eur=fddq.amount,
                        ddq_reference=fddq.ddq_reference,
                        customs_value=fddq.customs_value,
                        status=fddq.status or "unpaid",
                        payment_link=fddq.payment_link,
                        pdf_path=fddq.pdf_path,
                        odoo_id=fddq.odoo_id
                    )
                    db.add(cost)
                    costs_created += 1

            # Update shipment totals
            shipment.total_fret_usd = float(total_fret_usd)
            shipment.total_fret_eur = total_fret_eur
            shipment.total_fddq_eur = float(total_fddq_eur)
            shipment.total_cost_eur = total_fret_eur + float(total_fddq_eur)
            shipment.fret_status = fret_status
            shipment.fddq_status = fddq_status

        db.commit()

        result = {
            "status": "success",
            "shipments_created": shipments_created,
            "shipments_updated": shipments_updated,
            "costs_created": costs_created,
            "total_awbs": len(all_awbs)
        }

        print(f"Migration completed: {result}")
        return result

    except Exception as e:
        db.rollback()
        print(f"Migration failed: {e}")
        raise
    finally:
        db.close()


if __name__ == "__main__":
    migrate_existing_data()
