"""Migration script to convert existing data to new AWB-centric model."""
import json
from datetime import datetime
from sqlalchemy.orm import Session
from .database import SessionLocal, engine
from . import models as old_models
from . import models_new as new_models


def migrate_data():
    """Migrate existing data to new AWB-centric structure."""
    # Create new tables
    new_models.Base.metadata.create_all(bind=engine)

    db = SessionLocal()

    try:
        print("Starting migration to AWB-centric model...")

        # Step 1: Create Shipments from AWB entries
        awb_entries = db.query(old_models.AwbEntry).all()
        shipment_map = {}  # awb_number -> shipment_id

        for entry in awb_entries:
            if entry.awb_number in shipment_map:
                continue

            shipment = new_models.Shipment(
                awb_number=entry.awb_number,
                shipment_date=entry.shipment_date,
                origin=entry.origin,
                destination=entry.destination,
                shipper_name=entry.shipper_name,
                shipper_address=entry.shipper_address,
                shipper_city=entry.shipper_city,
                shipper_country=entry.shipper_country,
                shipper_account=entry.shipper_account,
                consignee_name=entry.consignee_name,
                consignee_address=entry.consignee_address,
                consignee_city=entry.consignee_city,
                consignee_country=entry.consignee_country,
                pieces=entry.pieces,
                weight_kg=entry.weight,
                chargeable_weight=entry.chargeable_weight,
                volume_weight=entry.volume_weight,
                dimensions=entry.dimensions,
                service_type=entry.service_type,
                product_code=entry.product_code,
                description=entry.description,
                reference=entry.reference,
            )
            db.add(shipment)
            db.flush()
            shipment_map[entry.awb_number] = shipment.id

            # Create FRET cost from AWB entry
            if entry.total_amount:
                fret_doc = entry.fret_document
                fret_inv = fret_doc.fret_invoice if fret_doc else None

                cost = new_models.ShipmentCost(
                    shipment_id=shipment.id,
                    cost_type="fret",
                    invoice_number=fret_inv.invoice_number if fret_inv else None,
                    invoice_date=fret_inv.invoice_date if fret_inv else None,
                    due_date=fret_inv.due_date if fret_inv else None,
                    amount=entry.total_amount,
                    currency=entry.currency or "USD",
                    freight_charges=entry.freight_charges,
                    fuel_surcharge=entry.fuel_surcharge,
                    other_charges=entry.other_charges,
                    discount=entry.discount,
                    status=fret_inv.status if fret_inv else "unpaid",
                    source_document=fret_doc.document_name if fret_doc else None,
                    pdf_path=fret_inv.pdf_path if fret_inv else None,
                )
                db.add(cost)

        print(f"Created {len(shipment_map)} shipments from AWB entries")

        # Step 2: Create shipments from FDDQ invoices that have AWB but no matching shipment
        fddq_invoices = db.query(old_models.FddqInvoice).filter(
            old_models.FddqInvoice.awb_number.isnot(None)
        ).all()

        for fddq in fddq_invoices:
            if fddq.awb_number not in shipment_map:
                # Create new shipment for this AWB
                shipment = new_models.Shipment(
                    awb_number=fddq.awb_number,
                )
                db.add(shipment)
                db.flush()
                shipment_map[fddq.awb_number] = shipment.id

            # Create FDDQ cost
            cost = new_models.ShipmentCost(
                shipment_id=shipment_map[fddq.awb_number],
                cost_type="fddq",
                invoice_number=fddq.invoice_number,
                invoice_date=fddq.invoice_date,
                due_date=fddq.due_date,
                amount=fddq.amount,
                amount_eur=fddq.amount,  # FDDQ is already in EUR
                currency="EUR",
                ddq_reference=fddq.ddq_reference,
                customs_value=fddq.customs_value,
                status=fddq.status,
                payment_link=fddq.payment_link,
                pdf_path=fddq.pdf_path,
            )
            db.add(cost)

        print(f"Added FDDQ costs, total shipments: {len(shipment_map)}")

        # Step 3: Migrate documents
        fret_docs = db.query(old_models.FretDocument).all()
        for doc in fret_docs:
            # Find associated shipments via AWB entries
            for awb_entry in doc.awb_entries:
                if awb_entry.awb_number in shipment_map:
                    ship_doc = new_models.ShipmentDocument(
                        shipment_id=shipment_map[awb_entry.awb_number],
                        document_name=doc.document_name,
                        document_type=doc.document_type,
                        pdf_path=doc.pdf_path,
                        parsed=doc.parsed,
                    )
                    db.add(ship_doc)

        db.commit()
        print("Migration completed successfully!")

        return {
            "shipments_created": len(shipment_map),
            "status": "success"
        }

    except Exception as e:
        db.rollback()
        print(f"Migration failed: {e}")
        raise

    finally:
        db.close()


if __name__ == "__main__":
    migrate_data()
