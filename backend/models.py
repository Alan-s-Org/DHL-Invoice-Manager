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
    """Factures FRET (transport) - format DHL25-xx-xxx."""
    __tablename__ = "fret_invoices"

    id = Column(Integer, primary_key=True, index=True)
    invoice_number = Column(String(50), unique=True, nullable=False, index=True)
    sequence_number = Column(String(50))  # ex: SBHIR00010165
    invoice_date = Column(Date)
    due_date = Column(Date)
    amount = Column(Numeric(10, 2))  # Total TTC
    amount_untaxed = Column(Numeric(10, 2))  # Total HT
    amount_tax = Column(Numeric(10, 2))  # TVA
    currency = Column(String(3), default="EUR")
    odoo_status = Column(String(20))  # Status from Odoo (paid/unpaid/overdue)
    status = Column(String(20))  # Computed status (can be overridden by payment proof)
    odoo_id = Column(Integer)
    pdf_path = Column(String(500))
    partner_name = Column(String(200))  # Client name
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
    total_amount = Column(Numeric(10, 2))
    freight_charges = Column(Numeric(10, 2))  # Frais de transport
    fuel_surcharge = Column(Numeric(10, 2))  # Surcharge carburant
    other_charges = Column(Numeric(10, 2))  # Autres frais
    discount = Column(Numeric(10, 2))  # Remise
    currency = Column(String(3), default="USD")
    service_type = Column(String(20))  # Express, Economy, etc.
    product_code = Column(String(10))  # P, D, X, etc.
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
    partner_name = Column(String(200))  # Client name
    odoo_id = Column(Integer)
    pdf_path = Column(String(500))
    created_at = Column(DateTime, default=datetime.utcnow)
    updated_at = Column(DateTime, onupdate=datetime.utcnow)

    # Relationships
    matches = relationship("InvoiceMatch", back_populates="fddq_invoice", cascade="all, delete-orphan")

    def __repr__(self):
        return f"<FddqInvoice {self.invoice_number}>"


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
