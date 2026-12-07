"""API routes: accounting."""
from datetime import datetime
from typing import Optional

from fastapi import APIRouter, Depends, Query
from fastapi.responses import StreamingResponse
from sqlalchemy.orm import Session

from ..database import get_db
from ..models import (
    FretInvoice, FddqInvoice, Shipment, ShipmentCost
)


router = APIRouter()


@router.get("/api/v2/accounting/summary")
async def get_accounting_summary_v2(
    year: Optional[int] = None,
    month: Optional[int] = None,
    db: Session = Depends(get_db)
):
    """Get accounting summary with paid/pending breakdown."""
    # Default to current year/month
    if year is None:
        year = datetime.now().year
    if month is None:
        month = datetime.now().month

    # Query all shipments for the period
    query = db.query(Shipment)

    # Note: This will be based on shipment_date - you might want invoice_date
    # For now, let's use shipment costs with invoice_date

    # Get all costs for the period
    costs_query = db.query(ShipmentCost)
    if year and month:
        from datetime import date
        start_date = date(year, month, 1)
        if month == 12:
            end_date = date(year + 1, 1, 1)
        else:
            end_date = date(year, month + 1, 1)
        costs_query = costs_query.filter(
            ShipmentCost.invoice_date >= start_date,
            ShipmentCost.invoice_date < end_date
        )
    elif year:
        from datetime import date
        start_date = date(year, 1, 1)
        end_date = date(year + 1, 1, 1)
        costs_query = costs_query.filter(
            ShipmentCost.invoice_date >= start_date,
            ShipmentCost.invoice_date < end_date
        )

    costs = costs_query.all()

    # Calculate totals
    fret_paid = sum(float(c.amount_eur or 0) for c in costs if c.cost_type == "fret" and c.status == "paid")
    fret_unpaid = sum(float(c.amount_eur or 0) for c in costs if c.cost_type == "fret" and c.status != "paid")
    fddq_paid = sum(float(c.amount_eur or 0) for c in costs if c.cost_type == "fddq" and c.status == "paid")
    fddq_unpaid = sum(float(c.amount_eur or 0) for c in costs if c.cost_type == "fddq" and c.status != "paid")

    total_paid = fret_paid + fddq_paid
    total_unpaid = fret_unpaid + fddq_unpaid

    # Get overdue invoices
    today = datetime.now().date()
    overdue = [c for c in costs if c.status != "paid" and c.due_date and c.due_date < today]

    return {
        "period": {
            "year": year,
            "month": month
        },
        "fret": {
            "paid": round(fret_paid, 2),
            "unpaid": round(fret_unpaid, 2),
            "total": round(fret_paid + fret_unpaid, 2),
            "count_paid": len([c for c in costs if c.cost_type == "fret" and c.status == "paid"]),
            "count_unpaid": len([c for c in costs if c.cost_type == "fret" and c.status != "paid"])
        },
        "fddq": {
            "paid": round(fddq_paid, 2),
            "unpaid": round(fddq_unpaid, 2),
            "total": round(fddq_paid + fddq_unpaid, 2),
            "count_paid": len([c for c in costs if c.cost_type == "fddq" and c.status == "paid"]),
            "count_unpaid": len([c for c in costs if c.cost_type == "fddq" and c.status != "paid"])
        },
        "totals": {
            "paid": round(total_paid, 2),
            "unpaid": round(total_unpaid, 2),
            "total": round(total_paid + total_unpaid, 2)
        },
        "overdue": {
            "count": len(overdue),
            "amount": round(sum(float(c.amount_eur or 0) for c in overdue), 2)
        }
    }



# ============== Accounting Endpoints ==============

@router.get("/api/accounting/summary")
def get_accounting_summary(
    year: Optional[int] = Query(None, description="Filter by year"),
    month: Optional[int] = Query(None, ge=1, le=12, description="Filter by month"),
    season: Optional[int] = Query(None, description="Filter by season (start year, e.g., 2025 = Sept 2025 - Aug 2026)"),
    db: Session = Depends(get_db)
):
    """Get accounting summary with totals by status.

    Season filter: A season runs from September to August of the following year.
    Example: season=2025 means September 2025 to August 2026.
    """
    from sqlalchemy import extract
    from datetime import date

    # Base queries
    fret_query = db.query(FretInvoice)
    fddq_query = db.query(FddqInvoice)

    # Apply date filters - Season takes precedence over year/month
    if season:
        # Season = Sept of season_year to Aug of season_year+1
        season_start = date(season, 9, 1)  # September 1st
        season_end = date(season + 1, 8, 31)  # August 31st of next year

        fret_query = fret_query.filter(
            FretInvoice.invoice_date >= season_start,
            FretInvoice.invoice_date <= season_end
        )
        fddq_query = fddq_query.filter(
            FddqInvoice.invoice_date >= season_start,
            FddqInvoice.invoice_date <= season_end
        )
    else:
        if year:
            fret_query = fret_query.filter(extract('year', FretInvoice.invoice_date) == year)
            fddq_query = fddq_query.filter(extract('year', FddqInvoice.invoice_date) == year)
        if month:
            fret_query = fret_query.filter(extract('month', FretInvoice.invoice_date) == month)
            fddq_query = fddq_query.filter(extract('month', FddqInvoice.invoice_date) == month)

    # FRET totals - separate regular invoices from credit notes (avoirs)
    fret_all = fret_query.all()
    fret_regular = [f for f in fret_all if not (f.invoice_number and f.invoice_number.startswith("RDHL"))]
    fret_credit_notes = [f for f in fret_all if f.invoice_number and f.invoice_number.startswith("RDHL")]

    # Count only regular invoices (avoirs are not counted as invoices to pay)
    fret_total = len(fret_regular)
    fret_paid = len([f for f in fret_regular if f.status == "paid"])
    fret_unpaid = len([f for f in fret_regular if f.status != "paid"])
    fret_credit_notes_count = len(fret_credit_notes)

    # Calculate amounts: subtract credit note amounts from totals
    fret_regular_total = sum(float(f.amount or 0) for f in fret_regular)
    fret_credit_notes_total = sum(float(f.amount or 0) for f in fret_credit_notes)

    # FRET total = regular invoices minus credit notes (no external FRET mixing)
    fddq_all = fddq_query.all()

    fret_amount_total = fret_regular_total - fret_credit_notes_total

    # For paid/unpaid: credit notes that are "paid" = refunds received (reduces net cash out)
    fret_regular_paid = sum(float(f.amount or 0) for f in fret_regular if f.status == "paid")
    fret_credit_notes_paid = sum(float(f.amount or 0) for f in fret_credit_notes if f.status == "paid")
    fret_amount_paid = max(fret_regular_paid - fret_credit_notes_paid, 0)

    fret_amount_unpaid = max(fret_amount_total - fret_amount_paid, 0)

    # FDDQ totals (using fddq_all already fetched above)
    fddq_total = len(fddq_all)
    fddq_paid = len([f for f in fddq_all if f.status == "paid"])
    fddq_unpaid = len([f for f in fddq_all if f.status != "paid"])
    fddq_amount_total = sum(float(f.amount or 0) for f in fddq_all)
    fddq_amount_paid = sum(float(f.amount or 0) for f in fddq_all if f.status == "paid")
    fddq_amount_unpaid = max(float(fddq_amount_total) - float(fddq_amount_paid), 0)

    # Overdue invoices (due date passed, not paid) - exclude credit notes
    today = datetime.now().date()
    fret_overdue = len([f for f in fret_regular if f.status != "paid" and f.due_date and f.due_date < today])
    fddq_overdue = fddq_query.filter(
        FddqInvoice.status != "paid",
        FddqInvoice.due_date < today
    ).count()

    return {
        "period": {
            "year": year,
            "month": month,
            "season": season,
            "season_label": f"Sept {season} - Aout {season + 1}" if season else None
        },
        "fret": {
            "total_count": fret_total,
            "paid_count": fret_paid,
            "unpaid_count": fret_unpaid,
            "overdue_count": fret_overdue,
            "total_amount": float(fret_amount_total),
            "paid_amount": float(fret_amount_paid),
            "unpaid_amount": float(fret_amount_unpaid),
            "credit_notes_count": fret_credit_notes_count,
            "credit_notes_amount": float(fret_credit_notes_total)
        },
        "fddq": {
            "total_count": fddq_total,
            "paid_count": fddq_paid,
            "unpaid_count": fddq_unpaid,
            "overdue_count": fddq_overdue,
            "total_amount": float(fddq_amount_total),
            "paid_amount": float(fddq_amount_paid),
            "unpaid_amount": float(fddq_amount_unpaid)
        },
        "combined": {
            "total_amount": float(fret_amount_total) + float(fddq_amount_total),
            "paid_amount": min(float(fret_amount_paid) + float(fddq_amount_paid), float(fret_amount_total) + float(fddq_amount_total)),
            "unpaid_amount": max(float(fret_amount_unpaid) + float(fddq_amount_unpaid), 0),
            "overdue_count": fret_overdue + fddq_overdue
        }
    }


@router.get("/api/accounting/monthly")
def get_monthly_breakdown(
    year: Optional[int] = Query(None, description="Year for breakdown"),
    season: Optional[int] = Query(None, description="Season start year (e.g., 2025 = Sept 2025 - Aug 2026)"),
    db: Session = Depends(get_db)
):
    """Get monthly breakdown of invoices for a year or season.

    Season mode: Returns months from September to August, spanning two calendar years.
    """
    from sqlalchemy import extract

    # Default to current year if neither is provided
    if not year and not season:
        year = datetime.now().year

    months = []

    if season:
        # Season mode: Sept(Y) -> Aug(Y+1)
        # Month order: 9, 10, 11, 12 (year=season), 1, 2, 3, 4, 5, 6, 7, 8 (year=season+1)
        month_sequence = [
            (season, 9), (season, 10), (season, 11), (season, 12),
            (season + 1, 1), (season + 1, 2), (season + 1, 3), (season + 1, 4),
            (season + 1, 5), (season + 1, 6), (season + 1, 7), (season + 1, 8)
        ]

        for yr, month in month_sequence:
            # FRET for this month - separate regular invoices from credit notes (avoirs)
            fret_invoices = db.query(FretInvoice).filter(
                extract('year', FretInvoice.invoice_date) == yr,
                extract('month', FretInvoice.invoice_date) == month
            ).all()

            fret_regular = [f for f in fret_invoices if not (f.invoice_number and f.invoice_number.startswith("RDHL"))]
            fret_credit_notes = [f for f in fret_invoices if f.invoice_number and f.invoice_number.startswith("RDHL")]

            # Calculate net amounts (regular - credit notes)
            fret_regular_total = sum(float(f.amount or 0) for f in fret_regular)
            fret_credit_notes_total = sum(float(f.amount or 0) for f in fret_credit_notes)
            fret_total = fret_regular_total - fret_credit_notes_total

            fret_regular_paid = sum(float(f.amount or 0) for f in fret_regular if f.status == "paid")
            fret_credit_notes_paid = sum(float(f.amount or 0) for f in fret_credit_notes if f.status == "paid")
            fret_paid = max(fret_regular_paid - fret_credit_notes_paid, 0)

            # FDDQ for this month
            fddq_invoices = db.query(FddqInvoice).filter(
                extract('year', FddqInvoice.invoice_date) == yr,
                extract('month', FddqInvoice.invoice_date) == month
            ).all()

            fddq_total = sum(float(f.amount or 0) for f in fddq_invoices)
            fddq_paid = sum(float(f.amount or 0) for f in fddq_invoices if f.status == "paid")

            months.append({
                "month": month,
                "year": yr,
                "fret": {
                    "count": len(fret_regular),
                    "total": fret_total,
                    "paid": fret_paid,
                    "unpaid": max(fret_total - fret_paid, 0),
                    "credit_notes_count": len(fret_credit_notes),
                    "credit_notes_amount": fret_credit_notes_total
                },
                "fddq": {
                    "count": len(fddq_invoices),
                    "total": fddq_total,
                    "paid": fddq_paid,
                    "unpaid": max(fddq_total - fddq_paid, 0)
                },
                "combined_total": fret_total + fddq_total,
                "combined_paid": min(fret_paid + fddq_paid, fret_total + fddq_total),
                "fret_total": fret_total,
                "fddq_total": fddq_total
            })

        return {
            "season": season,
            "season_label": f"Sept {season} - Aout {season + 1}",
            "months": months,
            "yearly_total": sum(m["combined_total"] for m in months),
            "yearly_paid": sum(m["combined_paid"] for m in months)
        }

    else:
        # Calendar year mode
        for month in range(1, 13):
            # FRET for this month - separate regular invoices from credit notes (avoirs)
            fret_invoices = db.query(FretInvoice).filter(
                extract('year', FretInvoice.invoice_date) == year,
                extract('month', FretInvoice.invoice_date) == month
            ).all()

            fret_regular = [f for f in fret_invoices if not (f.invoice_number and f.invoice_number.startswith("RDHL"))]
            fret_credit_notes = [f for f in fret_invoices if f.invoice_number and f.invoice_number.startswith("RDHL")]

            # Calculate net amounts (regular - credit notes)
            fret_regular_total = sum(float(f.amount or 0) for f in fret_regular)
            fret_credit_notes_total = sum(float(f.amount or 0) for f in fret_credit_notes)
            fret_total = fret_regular_total - fret_credit_notes_total

            fret_regular_paid = sum(float(f.amount or 0) for f in fret_regular if f.status == "paid")
            fret_credit_notes_paid = sum(float(f.amount or 0) for f in fret_credit_notes if f.status == "paid")
            fret_paid = max(fret_regular_paid - fret_credit_notes_paid, 0)

            # FDDQ for this month
            fddq_invoices = db.query(FddqInvoice).filter(
                extract('year', FddqInvoice.invoice_date) == year,
                extract('month', FddqInvoice.invoice_date) == month
            ).all()

            fddq_total = sum(float(f.amount or 0) for f in fddq_invoices)
            fddq_paid = sum(float(f.amount or 0) for f in fddq_invoices if f.status == "paid")

            months.append({
                "month": month,
                "year": year,
                "fret": {
                    "count": len(fret_regular),
                    "total": fret_total,
                    "paid": fret_paid,
                    "unpaid": max(fret_total - fret_paid, 0),
                    "credit_notes_count": len(fret_credit_notes),
                    "credit_notes_amount": fret_credit_notes_total
                },
                "fddq": {
                    "count": len(fddq_invoices),
                    "total": fddq_total,
                    "paid": fddq_paid,
                    "unpaid": max(fddq_total - fddq_paid, 0)
                },
                "combined_total": fret_total + fddq_total,
                "combined_paid": min(fret_paid + fddq_paid, fret_total + fddq_total),
                "fret_total": fret_total,
                "fddq_total": fddq_total
            })

        return {
            "year": year,
            "months": months,
            "yearly_total": sum(m["combined_total"] for m in months),
            "yearly_paid": sum(m["combined_paid"] for m in months)
        }


@router.get("/api/accounting/overdue")
def get_overdue_invoices(db: Session = Depends(get_db)):
    """Get all overdue unpaid invoices."""
    today = datetime.now().date()

    # Exclude credit notes (RDHL) from overdue - they are refunds, not invoices to pay
    fret_overdue = db.query(FretInvoice).filter(
        FretInvoice.status != "paid",
        FretInvoice.due_date < today,
        ~FretInvoice.invoice_number.like("RDHL%")
    ).order_by(FretInvoice.due_date.asc()).all()

    fddq_overdue = db.query(FddqInvoice).filter(
        FddqInvoice.status != "paid",
        FddqInvoice.due_date < today
    ).order_by(FddqInvoice.due_date.asc()).all()

    def days_overdue(due_date):
        if due_date:
            return (today - due_date).days
        return 0

    return {
        "fret": [
            {
                "id": f.id,
                "invoice_number": f.invoice_number,
                "amount": float(f.amount) if f.amount else 0,
                "due_date": f.due_date.isoformat() if f.due_date else None,
                "days_overdue": days_overdue(f.due_date)
            }
            for f in fret_overdue
        ],
        "fddq": [
            {
                "id": f.id,
                "invoice_number": f.invoice_number,
                "awb_number": f.awb_number,
                "amount": float(f.amount) if f.amount else 0,
                "due_date": f.due_date.isoformat() if f.due_date else None,
                "days_overdue": days_overdue(f.due_date)
            }
            for f in fddq_overdue
        ],
        "total_overdue_amount": sum(float(f.amount or 0) for f in fret_overdue) + sum(float(f.amount or 0) for f in fddq_overdue),
        "total_overdue_count": len(fret_overdue) + len(fddq_overdue)
    }


@router.get("/api/accounting/export")
def export_invoices(
    type: str = Query(..., description="Invoice type: fret, fddq, or all"),
    format: str = Query("csv", description="Export format: csv"),
    year: Optional[int] = Query(None),
    month: Optional[int] = Query(None),
    status: Optional[str] = Query(None),
    season: Optional[int] = Query(None, description="Season start year (Sept → Aug)"),
    db: Session = Depends(get_db)
):
    """Export invoices to CSV format."""
    from datetime import date
    from sqlalchemy import extract
    import csv
    import io

    if season and month:
        year = season if month >= 9 else season + 1

    def period(query, model):
        """Same period filter for every export type."""
        if season and not month:
            query = query.filter(
                model.invoice_date >= date(season, 9, 1),
                model.invoice_date < date(season + 1, 9, 1),
            )
        if year:
            query = query.filter(extract('year', model.invoice_date) == year)
        if month:
            query = query.filter(extract('month', model.invoice_date) == month)
        if status:
            query = query.filter(model.status == status)
        return query

    # Build query based on type
    if type == "fret":
        query = period(db.query(FretInvoice), FretInvoice)
        invoices = query.order_by(FretInvoice.invoice_date.desc()).all()

        # Create CSV
        output = io.StringIO()
        writer = csv.writer(output, delimiter=';')
        writer.writerow([
            "Numero", "Date Facture", "Date Echeance", "Montant TTC",
            "Montant HT", "TVA", "Statut", "Statut Odoo", "Client"
        ])
        for inv in invoices:
            writer.writerow([
                inv.invoice_number,
                inv.invoice_date.strftime("%d/%m/%Y") if inv.invoice_date else "",
                inv.due_date.strftime("%d/%m/%Y") if inv.due_date else "",
                f"{float(inv.amount or 0):.2f}".replace(".", ","),
                f"{float(inv.amount_untaxed or 0):.2f}".replace(".", ","),
                f"{float(inv.amount_tax or 0):.2f}".replace(".", ","),
                inv.status or "",
                inv.odoo_status or "",
                inv.partner_name or ""
            ])

    elif type == "fddq":
        query = period(db.query(FddqInvoice), FddqInvoice)
        invoices = query.order_by(FddqInvoice.invoice_date.desc()).all()

        output = io.StringIO()
        writer = csv.writer(output, delimiter=';')
        writer.writerow([
            "Numero", "AWB", "Reference DDQ", "Date Facture", "Date Echeance",
            "Montant TTC", "Montant HT", "TVA", "Valeur Douane", "Statut", "Expediteur"
        ])
        for inv in invoices:
            writer.writerow([
                inv.invoice_number,
                inv.awb_number or "",
                inv.ddq_reference or "",
                inv.invoice_date.strftime("%d/%m/%Y") if inv.invoice_date else "",
                inv.due_date.strftime("%d/%m/%Y") if inv.due_date else "",
                f"{float(inv.amount or 0):.2f}".replace(".", ","),
                f"{float(inv.amount_untaxed or 0):.2f}".replace(".", ","),
                f"{float(inv.amount_tax or 0):.2f}".replace(".", ","),
                f"{float(inv.customs_value or 0):.2f}".replace(".", ","),
                inv.status or "",
                inv.shipper_name or ""
            ])

    else:  # all - combined export
        fret_invoices = period(db.query(FretInvoice), FretInvoice).order_by(FretInvoice.invoice_date.desc()).all()
        fddq_invoices = period(db.query(FddqInvoice), FddqInvoice).order_by(FddqInvoice.invoice_date.desc()).all()

        output = io.StringIO()
        writer = csv.writer(output, delimiter=';')
        writer.writerow([
            "Type", "Numero", "AWB", "Date Facture", "Date Echeance",
            "Montant TTC", "Statut"
        ])
        for inv in fret_invoices:
            writer.writerow([
                "FRET",
                inv.invoice_number,
                "",
                inv.invoice_date.strftime("%d/%m/%Y") if inv.invoice_date else "",
                inv.due_date.strftime("%d/%m/%Y") if inv.due_date else "",
                f"{float(inv.amount or 0):.2f}".replace(".", ","),
                inv.status or ""
            ])
        for inv in fddq_invoices:
            writer.writerow([
                "FDDQ",
                inv.invoice_number,
                inv.awb_number or "",
                inv.invoice_date.strftime("%d/%m/%Y") if inv.invoice_date else "",
                inv.due_date.strftime("%d/%m/%Y") if inv.due_date else "",
                f"{float(inv.amount or 0):.2f}".replace(".", ","),
                inv.status or ""
            ])

    output.seek(0)

    # Generate filename
    filename_parts = ["export", type]
    if season and not month:
        filename_parts.append(f"saison{season}")
    elif year:
        filename_parts.append(str(year))
    if month:
        filename_parts.append(f"{month:02d}")
    filename = "_".join(filename_parts) + ".csv"

    return StreamingResponse(
        iter([output.getvalue()]),
        media_type="text/csv",
        headers={"Content-Disposition": f"attachment; filename={filename}"}
    )
