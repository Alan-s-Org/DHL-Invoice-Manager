"""SQLAlchemy models for DHL Invoice Matcher."""
from datetime import datetime
from decimal import Decimal
from sqlalchemy import (
    Column, Integer, String, Date, DateTime, Boolean,
    ForeignKey, Numeric, Text, Index, UniqueConstraint
)
from sqlalchemy.orm import relationship
from .database import Base


class FretInvoice(Base):
    """Factures FRET (transport) - format DHL25-xx-xxx or RDHL (credit notes/avoirs)."""
    __tablename__ = "fret_invoices"

    id = Column(Integer, primary_key=True, index=True)
    invoice_number = Column(String(50), unique=True, nullable=False, index=True)
    sequence_number = Column(String(50), index=True)  # ex: SBHR000009080 - links to OB
    invoice_date = Column(Date)
    due_date = Column(Date)
    amount = Column(Numeric(10, 2))  # Total TTC in EUR (negative for credit notes)
    amount_usd = Column(Numeric(10, 2))  # Original amount in USD (from OB)
    amount_untaxed = Column(Numeric(10, 2))  # Total HT
    amount_tax = Column(Numeric(10, 2))  # TVA
    exchange_rate = Column(Numeric(10, 6))  # EUR/USD rate used for conversion
    currency = Column(String(3), default="EUR")
    odoo_status = Column(String(20))  # Status from Odoo (paid/unpaid/overdue)
    status = Column(String(20))  # Computed status (can be overridden by payment proof)
    odoo_id = Column(Integer)
    is_credit_note = Column(Boolean, default=False)  # True for RDHL invoices (avoirs)
    pdf_path = Column(String(500))
    partner_name = Column(String(200))  # Client name
    shipment_count = Column(Integer)  # Number of shipments in this invoice
    total_weight_kg = Column(Numeric(10, 2))  # Total weight in kg
    created_at = Column(DateTime, default=datetime.utcnow)
    updated_at = Column(DateTime, onupdate=datetime.utcnow)

    # Relationships
    documents = relationship("FretDocument", back_populates="fret_invoice", cascade="all, delete-orphan")
    matches = relationship("InvoiceMatch", back_populates="fret_invoice", cascade="all, delete-orphan")

    def __repr__(self):
        return f"<FretInvoice {self.invoice_number}>"


class FretDocument(Base):
    """Documents OB/IB attachés aux factures FRET."""
    __tablename__ = "fret_documents"

    id = Column(Integer, primary_key=True, index=True)
    fret_invoice_id = Column(Integer, ForeignKey("fret_invoices.id"), nullable=False)
    document_name = Column(String(200))  # OB_1229-p1.pdf
    document_type = Column(String(10))  # OB ou IB
    sequence_number = Column(String(50), index=True)  # SBHR... from OB header
    account_number = Column(String(50))  # DHL account number
    total_usd = Column(Numeric(10, 2))  # Total from OB in USD
    pdf_path = Column(String(500))
    parsed = Column(Boolean, default=False)
    created_at = Column(DateTime, default=datetime.utcnow)

    # Relationships
    fret_invoice = relationship("FretInvoice", back_populates="documents")
    awb_entries = relationship("AwbEntry", back_populates="fret_document", cascade="all, delete-orphan")

    def __repr__(self):
        return f"<FretDocument {self.document_name}>"


class AwbEntry(Base):
    """AWB extraits des documents OB/IB."""
    __tablename__ = "awb_entries"

    id = Column(Integer, primary_key=True, index=True)
    fret_document_id = Column(Integer, ForeignKey("fret_documents.id"), nullable=False)
    awb_number = Column(String(20), nullable=False, index=True)  # 10 chiffres
    shipment_date = Column(Date)
    origin = Column(String(10))  # SBH
    destination = Column(String(10))  # ZYP
    pieces = Column(Integer)
    weight = Column(Numeric(10, 2))
    chargeable_weight = Column(Numeric(10, 2))  # Poids taxable
    volume_weight = Column(Numeric(10, 2))  # Poids volumetrique
    dimensions = Column(String(100))  # LxWxH
    total_amount = Column(Numeric(10, 2))  # Sub Total in USD from OB
    total_amount_eur = Column(Numeric(10, 2))  # Converted to EUR using invoice rate
    freight_charges = Column(Numeric(10, 2))  # Frais de transport
    fuel_surcharge = Column(Numeric(10, 2))  # Surcharge carburant
    other_charges = Column(Numeric(10, 2))  # Autres frais
    discount = Column(Numeric(10, 2))  # Remise
    currency = Column(String(3), default="USD")
    service_type = Column(String(50))  # Express Worldwide, etc.
    product_code = Column(String(10))  # P, D, X, B, etc.
    shipper_name = Column(String(200))
    shipper_address = Column(Text)
    shipper_city = Column(String(100))
    shipper_country = Column(String(50))
    shipper_account = Column(String(50))
    consignee_name = Column(String(200))
    consignee_address = Column(Text)
    consignee_city = Column(String(100))
    consignee_country = Column(String(50))
    description = Column(Text)  # Description marchandises
    reference = Column(String(100))  # Reference client
    created_at = Column(DateTime, default=datetime.utcnow)

    # Relationships
    fret_document = relationship("FretDocument", back_populates="awb_entries")

    def __repr__(self):
        return f"<AwbEntry {self.awb_number}>"


class FddqInvoice(Base):
    """Factures FDDQ (droit de quai) - format FDDQ26-xxxxx."""
    __tablename__ = "fddq_invoices"

    id = Column(Integer, primary_key=True, index=True)
    invoice_number = Column(String(50), unique=True, nullable=False, index=True)
    awb_number = Column(String(20), index=True)  # Clé de matching
    ddq_reference = Column(String(50))  # DDQ202601-01594
    customs_value = Column(Numeric(10, 2))
    invoice_date = Column(Date)
    due_date = Column(Date)
    amount = Column(Numeric(10, 2))  # Total TTC
    amount_untaxed = Column(Numeric(10, 2))  # Total HT
    amount_tax = Column(Numeric(10, 2))  # TVA
    currency = Column(String(3), default="EUR")
    odoo_status = Column(String(20))  # Status from Odoo
    status = Column(String(20))  # Computed status (can be overridden)
    payment_link = Column(String(500))  # Payzen payment link from Odoo
    shipper_name = Column(String(200))
    shipper_address = Column(Text)
    consignee_name = Column(String(200))  # Destinataire (from FDDQ PDF)
    consignee_address = Column(Text)
    partner_name = Column(String(200))  # Client name
    odoo_id = Column(Integer)
    pdf_path = Column(String(500))
    standalone = Column(Boolean, default=False)  # DDQ seule, sans facture FRET attendue
    # External FRET tracking (when freight is paid elsewhere)
    external_fret_amount = Column(Numeric(10, 2))  # Montant FRET externe
    external_fret_currency = Column(String(3), default="EUR")  # Devise du FRET externe
    origin_override = Column(String(10))  # Override origin (e.g., "MIL")
    destination_override = Column(String(10))  # Override destination (e.g., "SBH")
    created_at = Column(DateTime, default=datetime.utcnow)
    updated_at = Column(DateTime, onupdate=datetime.utcnow)

    # Relationships
    matches = relationship("InvoiceMatch", back_populates="fddq_invoice", cascade="all, delete-orphan")
    documents = relationship("FddqDocument", back_populates="fddq_invoice", cascade="all, delete-orphan")

    def __repr__(self):
        return f"<FddqInvoice {self.invoice_number}>"


class FddqDocument(Base):
    """Documents attachés aux factures FDDQ (declaration, invoice)."""
    __tablename__ = "fddq_documents"

    id = Column(Integer, primary_key=True, index=True)
    fddq_invoice_id = Column(Integer, ForeignKey("fddq_invoices.id"), nullable=False)
    document_name = Column(String(200))  # declaration_123456.pdf, 123456_invoice.pdf
    document_type = Column(String(20))  # 'declaration' ou 'invoice'
    pdf_path = Column(String(500))
    created_at = Column(DateTime, default=datetime.utcnow)

    # Relationships
    fddq_invoice = relationship("FddqInvoice", back_populates="documents")

    def __repr__(self):
        return f"<FddqDocument {self.document_name}>"


class InvoiceMatch(Base):
    """Table de matching FRET <-> FDDQ via AWB."""
    __tablename__ = "invoice_matches"

    id = Column(Integer, primary_key=True, index=True)
    fret_invoice_id = Column(Integer, ForeignKey("fret_invoices.id"), nullable=False)
    fddq_invoice_id = Column(Integer, ForeignKey("fddq_invoices.id"), nullable=False)
    awb_number = Column(String(20), nullable=False)
    matched_at = Column(DateTime, default=datetime.utcnow)

    # Unique constraint
    __table_args__ = (
        UniqueConstraint('fret_invoice_id', 'fddq_invoice_id', name='uq_fret_fddq'),
    )

    # Relationships
    fret_invoice = relationship("FretInvoice", back_populates="matches")
    fddq_invoice = relationship("FddqInvoice", back_populates="matches")

    def __repr__(self):
        return f"<InvoiceMatch FRET:{self.fret_invoice_id} <-> FDDQ:{self.fddq_invoice_id}>"


class SyncLog(Base):
    """Log des synchronisations."""
    __tablename__ = "sync_logs"

    id = Column(Integer, primary_key=True, index=True)
    started_at = Column(DateTime, default=datetime.utcnow)
    completed_at = Column(DateTime)
    status = Column(String(20))  # success, error, in_progress
    fret_synced = Column(Integer, default=0)
    fddq_synced = Column(Integer, default=0)
    new_matches = Column(Integer, default=0)
    error_message = Column(Text)

    def __repr__(self):
        return f"<SyncLog {self.id} - {self.status}>"


class PaymentProof(Base):
    """Preuves de paiement (PDF ou images)."""
    __tablename__ = "payment_proofs"

    id = Column(Integer, primary_key=True, index=True)
    invoice_type = Column(String(10), nullable=False)  # 'fret' ou 'fddq'
    invoice_id = Column(Integer, nullable=False)
    filename = Column(String(255), nullable=False)
    file_type = Column(String(10), nullable=False)  # 'pdf', 'image'
    file_path = Column(String(500), nullable=False)
    uploaded_at = Column(DateTime, default=datetime.utcnow)

    __table_args__ = (
        Index('ix_payment_proofs_invoice', 'invoice_type', 'invoice_id'),
    )

    def __repr__(self):
        return f"<PaymentProof {self.id} - {self.filename}>"


class InvoiceNote(Base):
    """Notes attachées aux factures."""
    __tablename__ = "invoice_notes"

    id = Column(Integer, primary_key=True, index=True)
    invoice_type = Column(String(10), nullable=False)  # 'fret' ou 'fddq'
    invoice_id = Column(Integer, nullable=False)
    content = Column(Text, nullable=False)
    created_at = Column(DateTime, default=datetime.utcnow)
    updated_at = Column(DateTime, onupdate=datetime.utcnow)

    __table_args__ = (
        Index('ix_invoice_notes_invoice', 'invoice_type', 'invoice_id'),
    )

    def __repr__(self):
        return f"<InvoiceNote {self.id} - {self.invoice_type}:{self.invoice_id}>"


# ============== NEW AWB-CENTRIC MODELS ==============

class Shipment(Base):
    """Central entity: each AWB represents a shipment with all its costs."""
    __tablename__ = "shipments"

    id = Column(Integer, primary_key=True, index=True)
    awb_number = Column(String(20), unique=True, nullable=False, index=True)
    custom_name = Column(String(200))  # User-defined name for easy identification

    # Shipment details
    shipment_date = Column(Date)
    origin = Column(String(10))
    destination = Column(String(10))
    direction = Column(String(10))  # 'outgoing' (origin=SBH) or 'incoming' (dest=SBH)

    # Shipper info
    shipper_name = Column(String(200))
    shipper_address = Column(Text)
    shipper_city = Column(String(100))
    shipper_country = Column(String(50))

    # Consignee info
    consignee_name = Column(String(200))
    consignee_address = Column(Text)
    consignee_city = Column(String(100))
    consignee_country = Column(String(50))

    # Shipment specs
    pieces = Column(Integer)
    weight_kg = Column(Numeric(10, 2))
    service_type = Column(String(50))
    description = Column(Text)

    # Totals (denormalized for performance)
    total_fret_usd = Column(Numeric(10, 2), default=0)
    total_fret_eur = Column(Numeric(10, 2), default=0)
    total_fddq_eur = Column(Numeric(10, 2), default=0)
    total_cost_eur = Column(Numeric(10, 2), default=0)

    # Payment status
    fret_status = Column(String(20), default="unpaid")
    fddq_status = Column(String(20), default="unpaid")

    # DDQ-only flag (user-declared: this shipment intentionally has no FRET)
    is_ddq_only = Column(Boolean, default=False)

    # Metadata
    created_at = Column(DateTime, default=datetime.utcnow)
    updated_at = Column(DateTime, onupdate=datetime.utcnow)

    # Relationships
    costs = relationship("ShipmentCost", back_populates="shipment", cascade="all, delete-orphan")
    notes = relationship("ShipmentNote", back_populates="shipment", cascade="all, delete-orphan")

    def __repr__(self):
        return f"<Shipment AWB:{self.awb_number}>"


class ShipmentCost(Base):
    """Individual costs for a shipment (FRET invoice, FDDQ invoice, etc.)."""
    __tablename__ = "shipment_costs"

    id = Column(Integer, primary_key=True, index=True)
    shipment_id = Column(Integer, ForeignKey("shipments.id"), nullable=False)

    # Cost type
    cost_type = Column(String(20), nullable=False)  # 'fret', 'fddq'

    # Invoice reference
    invoice_number = Column(String(50), index=True)
    invoice_date = Column(Date)
    due_date = Column(Date)

    # Amounts
    amount = Column(Numeric(10, 2))
    currency = Column(String(3), default="EUR")
    amount_eur = Column(Numeric(10, 2))
    exchange_rate = Column(Numeric(10, 6))

    # FDDQ specific
    ddq_reference = Column(String(50))
    customs_value = Column(Numeric(10, 2))

    # Status
    status = Column(String(20), default="unpaid")
    payment_date = Column(Date)
    payment_link = Column(String(500))

    # Source
    source_document = Column(String(200))
    pdf_path = Column(String(500))
    odoo_id = Column(Integer)

    # Refund tracking (for avoir/credit note logic)
    is_refunded = Column(Boolean, default=False)  # True if this invoice was refunded by an avoir
    refunded_by_invoice = Column(String(50))  # Invoice number of the avoir that refunds this

    created_at = Column(DateTime, default=datetime.utcnow)
    updated_at = Column(DateTime, onupdate=datetime.utcnow)

    # Relationships
    shipment = relationship("Shipment", back_populates="costs")

    def __repr__(self):
        return f"<ShipmentCost {self.cost_type}:{self.invoice_number}>"


class ShipmentNote(Base):
    """Notes for shipments."""
    __tablename__ = "shipment_notes"

    id = Column(Integer, primary_key=True, index=True)
    shipment_id = Column(Integer, ForeignKey("shipments.id"), nullable=False)
    content = Column(Text, nullable=False)
    created_at = Column(DateTime, default=datetime.utcnow)
    updated_at = Column(DateTime, onupdate=datetime.utcnow)

    shipment = relationship("Shipment", back_populates="notes")

    def __repr__(self):
        return f"<ShipmentNote {self.id}>"


class SyncTask(Base):
    """Background sync task - persists across page reloads."""
    __tablename__ = "sync_tasks"

    id = Column(Integer, primary_key=True, index=True)
    task_type = Column(String(50), default="odoo_sync")
    status = Column(String(20), default="pending")  # pending, running, completed, error

    # Progress (stored in DB for persistence)
    phase = Column(String(50))
    message = Column(String(500))
    progress_percent = Column(Integer, default=0)

    # Counters
    fret_total = Column(Integer, default=0)
    fret_processed = Column(Integer, default=0)
    fret_new = Column(Integer, default=0)
    fddq_total = Column(Integer, default=0)
    fddq_processed = Column(Integer, default=0)
    fddq_new = Column(Integer, default=0)
    documents_total = Column(Integer, default=0)
    documents_parsed = Column(Integer, default=0)
    shipments_created = Column(Integer, default=0)

    # New unpaid (JSON)
    new_unpaid_json = Column(Text)

    # Errors
    error_message = Column(Text)

    # Timing
    started_at = Column(DateTime, default=datetime.utcnow)
    completed_at = Column(DateTime)

    def __repr__(self):
        return f"<SyncTask {self.id} - {self.status}>"


class AppSetting(Base):
    """Application settings."""
    __tablename__ = "app_settings"

    id = Column(Integer, primary_key=True, index=True)
    key = Column(String(100), unique=True, nullable=False)
    value = Column(Text)
    updated_at = Column(DateTime, onupdate=datetime.utcnow)

    def __repr__(self):
        return f"<AppSetting {self.key}>"


class ParsingError(Base):
    """
    Persistent storage for parsing errors.
    Allows review of failed/problematic parsing attempts.
    """
    __tablename__ = "parsing_errors"

    id = Column(Integer, primary_key=True, index=True)
    document_type = Column(String(20), nullable=False)  # 'fddq', 'ob', 'antelope'
    document_path = Column(String(500))
    document_name = Column(String(200))
    error_type = Column(String(50), nullable=False)  # 'validation', 'parsing', 'conversion'
    field_name = Column(String(50))  # Which field failed
    error_message = Column(Text, nullable=False)
    actual_value = Column(String(200))  # What was found
    expected_value = Column(String(200))  # What was expected
    resolved = Column(Boolean, default=False)  # Mark as resolved after fixing
    created_at = Column(DateTime, default=datetime.utcnow)

    __table_args__ = (
        Index('ix_parsing_errors_type_date', 'document_type', 'created_at'),
        Index('ix_parsing_errors_resolved', 'resolved'),
    )

    def __repr__(self):
        return f"<ParsingError {self.id} - {self.document_type}: {self.error_type}>"
