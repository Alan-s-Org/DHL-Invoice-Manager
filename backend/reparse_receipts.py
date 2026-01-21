#!/usr/bin/env python3
"""
Script to re-parse all existing receipt PDFs and update address/destination data.
Run directly on the server: python reparse_receipts.py
"""
import sys
from pathlib import Path

# Add backend to path
sys.path.insert(0, str(Path(__file__).parent))

from sqlalchemy.orm import Session
from models import TrackedShipment, Shipment, SessionLocal
from pdf_parser import PdfParser


def reparse_all_receipts():
    """Re-parse all existing receipts and update database."""
    db: Session = SessionLocal()

    try:
        # Find all tracked shipments with a receipt PDF
        shipments_with_receipts = db.query(TrackedShipment).filter(
            TrackedShipment.receipt_pdf_path.isnot(None)
        ).all()

        print(f"Found {len(shipments_with_receipts)} shipments with receipts")
        print("-" * 60)

        updated = 0
        skipped = 0
        errors = 0

        for tracked in shipments_with_receipts:
            try:
                receipt_path = Path(tracked.receipt_pdf_path)
                if not receipt_path.exists():
                    print(f"[SKIP] AWB {tracked.awb_number}: File not found")
                    skipped += 1
                    continue

                # Re-parse the receipt
                receipt_data = PdfParser.parse_shipping_receipt(str(receipt_path))

                if not receipt_data.get("awb_number"):
                    print(f"[SKIP] AWB {tracked.awb_number}: Could not parse")
                    skipped += 1
                    continue

                # Track what was updated
                changes = []

                # Update destination from country code
                old_dest = tracked.destination
                if receipt_data.get("consignee_country_code"):
                    if not tracked.destination:
                        tracked.destination = receipt_data["consignee_country_code"]
                        changes.append(f"destination: None -> {receipt_data['consignee_country_code']}")
                    elif tracked.destination != receipt_data["consignee_country_code"]:
                        # Update even if exists (new parser is more accurate)
                        tracked.destination = receipt_data["consignee_country_code"]
                        changes.append(f"destination: {old_dest} -> {receipt_data['consignee_country_code']}")

                # Update consignee address
                if receipt_data.get("consignee_address"):
                    old_addr = tracked.consignee_address
                    new_addr = receipt_data["consignee_address"]
                    if not old_addr or ("|" in new_addr and "|" not in (old_addr or "")):
                        tracked.consignee_address = new_addr
                        changes.append(f"address updated")

                # Update consignee city
                if receipt_data.get("consignee_city") and not tracked.consignee_city:
                    tracked.consignee_city = receipt_data["consignee_city"]
                    changes.append(f"city: {receipt_data['consignee_city']}")

                # Update destination_city
                if receipt_data.get("consignee_city") and not tracked.destination_city:
                    tracked.destination_city = receipt_data["consignee_city"]

                # Update consignee country
                if receipt_data.get("consignee_country") and not tracked.consignee_country:
                    tracked.consignee_country = receipt_data["consignee_country"]
                    changes.append(f"country: {receipt_data['consignee_country']}")

                # Update weight_lbs (always update from receipt as source of truth)
                if receipt_data.get("weight_billable_lbs"):
                    old_lbs = tracked.weight_lbs
                    tracked.weight_lbs = receipt_data["weight_billable_lbs"]
                    if old_lbs != receipt_data["weight_billable_lbs"]:
                        changes.append(f"weight_lbs: {old_lbs} -> {receipt_data['weight_billable_lbs']}")

                # Update weight_kg from billable weight
                if receipt_data.get("weight_billable"):
                    old_kg = tracked.weight_kg
                    tracked.weight_kg = receipt_data["weight_billable"]
                    if old_kg != receipt_data["weight_billable"]:
                        changes.append(f"weight_kg: {old_kg} -> {receipt_data['weight_billable']}")

                # Update quote_amount_usd from estimated rate
                if receipt_data.get("estimated_rate_usd"):
                    old_quote = tracked.quote_amount_usd
                    tracked.quote_amount_usd = receipt_data["estimated_rate_usd"]
                    if old_quote != receipt_data["estimated_rate_usd"]:
                        changes.append(f"quote: {old_quote} -> {receipt_data['estimated_rate_usd']} USD")

                # Also update linked Shipment
                if tracked.shipment_id:
                    shipment = db.query(Shipment).filter(Shipment.id == tracked.shipment_id).first()
                    if shipment:
                        if receipt_data.get("consignee_country_code") and not shipment.destination:
                            shipment.destination = receipt_data["consignee_country_code"]
                        if receipt_data.get("consignee_address"):
                            old_addr = shipment.consignee_address
                            new_addr = receipt_data["consignee_address"]
                            if not old_addr or ("|" in new_addr and "|" not in (old_addr or "")):
                                shipment.consignee_address = new_addr
                        if receipt_data.get("consignee_city") and not shipment.consignee_city:
                            shipment.consignee_city = receipt_data["consignee_city"]
                        if receipt_data.get("consignee_country") and not shipment.consignee_country:
                            shipment.consignee_country = receipt_data["consignee_country"]
                        # Update weight_lbs
                        if receipt_data.get("weight_billable_lbs"):
                            shipment.weight_lbs = receipt_data["weight_billable_lbs"]
                        # Update weight_kg
                        if receipt_data.get("weight_billable"):
                            shipment.weight_kg = receipt_data["weight_billable"]
                        # Update quote_amount_usd
                        if receipt_data.get("estimated_rate_usd"):
                            shipment.quote_amount_usd = receipt_data["estimated_rate_usd"]

                if changes:
                    print(f"[OK]   AWB {tracked.awb_number}: {', '.join(changes)}")
                    updated += 1
                else:
                    print(f"[SKIP] AWB {tracked.awb_number}: No changes needed")
                    skipped += 1

            except Exception as e:
                print(f"[ERR]  AWB {tracked.awb_number}: {e}")
                errors += 1

        db.commit()

        print("-" * 60)
        print(f"Done! Updated: {updated}, Skipped: {skipped}, Errors: {errors}")

    finally:
        db.close()


if __name__ == "__main__":
    reparse_all_receipts()
