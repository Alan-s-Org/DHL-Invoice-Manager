"""New AWB-centric data models for DHL Invoice Manager."""
from datetime import datetime
from decimal import Decimal
from sqlalchemy import (
    Column, Integer, String, Date, DateTime, Boolean,
    ForeignKey, Numeric, Text, Index, Enum
)
from sqlalchemy.orm import relationship
from .database import Base
import enum


class CostType(str, enum.Enum):
    FRET = "fret"
    FDDQ = "fddq"
    OTHER = "other"


class PaymentStatus(str, enum.Enum):
    UNPAID = "unpaid"
    PAID = "paid"
    PARTIAL = "partial"


class Shipment(Base):
    """Central entity: each AWB represents a shipment."""
    __tablename__ = "shipments"

    id = Column(Integer, primary_key=True, index=True)
    awb_number = Column(String(20), unique=True, nullable=False, index=True)

    # Shipment details
    shipment_date = Column(Date)
    origin = Column(String(10))  # Airport code (SXM, CDG, etc.)
    destination = Column(String(10))

    # Shipper info
    shipper_name = Column(String(200))
    shipper_address = Column(Text)
    shipper_city = Column(String(100))
    shipper_country = Column(String(50))
    shipper_account = Column(String(50))

    # Consignee info
    consignee_name = Column(String(200))
    consignee_address = Column(Text)
    consignee_city = Column(String(100))
    consignee_country = Column(String(50))

    # Shipment specs
    pieces = Column(Integer)
    weight_kg = Column(Numeric(10, 2))
    chargeable_weight = Column(Numeric(10, 2))
    volume_weight = Column(Numeric(10, 2))
    dimensions = Column(String(100))

    # Service info
    service_type = Column(String(50))  # EXPRESS WORLDWIDE, etc.
    product_code = Column(String(10))  # P, D, X, etc.
    description = Column(Text)
    reference = Column(String(100))

    # Metadata
    created_at = Column(DateTime, default=datetime.utcnow)
    updated_at = Column(DateTime, onupdate=datetime.utcnow)

    # Relationships
    costs = relationship("ShipmentCost", back_populates="shipment", cascade="all, delete-orphan")
    documents = relationship("ShipmentDocument", back_populates="shipment", cascade="all, delete-orphan")
    notes = relationship("ShipmentNote", back_populates="shipment", cascade="all, delete-orphan")

    @property
    def total_fret_eur(self):
        """Total FRET costs in EUR."""
        return sum(c.amount_eur or 0 for c in self.costs if c.cost_type == CostType.FRET)

    @property
    def total_fddq_eur(self):
        """Total FDDQ costs in EUR."""
        return sum(c.amount_eur or 0 for c in self.costs if c.cost_type == CostType.FDDQ)

    @property
    def total_cost_eur(self):
        """Total all costs in EUR."""
        return sum(c.amount_eur or 0 for c in self.costs)

    def __repr__(self):
        return f"<Shipment AWB:{self.awb_number}>"


class ShipmentCost(Base):
    """Costs associated with a shipment (FRET, FDDQ, etc.)."""
    __tablename__ = "shipment_costs"

    id = Column(Integer, primary_key=True, index=True)
    shipment_id = Column(Integer, ForeignKey("shipments.id"), nullable=False)

    # Cost type
    cost_type = Column(String(20), nullable=False)  # 'fret', 'fddq', 'other'

    # Invoice info
    invoice_number = Column(String(50), index=True)
    invoice_date = Column(Date)
    due_date = Column(Date)

    # Amounts
    amount = Column(Numeric(10, 2))  # Original amount
    currency = Column(String(3), default="EUR")
    amount_eur = Column(Numeric(10, 2))  # Converted to EUR
    exchange_rate = Column(Numeric(10, 6))  # Rate used for conversion

    # For FRET: breakdown
    freight_charges = Column(Numeric(10, 2))
    fuel_surcharge = Column(Numeric(10, 2))
    other_charges = Column(Numeric(10, 2))
    discount = Column(Numeric(10, 2))

    # For FDDQ: specific fields
    ddq_reference = Column(String(50))
    customs_value = Column(Numeric(10, 2))

    # Payment status
    status = Column(String(20), default="unpaid")  # unpaid, paid, partial
    payment_date = Column(Date)
    payment_reference = Column(String(100))
    payment_link = Column(String(500))  # Payzen or other payment link

    # Source document
    source_document = Column(String(200))  # OB_1234.pdf, etc.
    pdf_path = Column(String(500))

    # Metadata
    created_at = Column(DateTime, default=datetime.utcnow)
    updated_at = Column(DateTime, onupdate=datetime.utcnow)

    # Relationships
    shipment = relationship("Shipment", back_populates="costs")
    payment_proofs = relationship("PaymentProof", back_populates="cost", cascade="all, delete-orphan")

    def __repr__(self):
        return f"<ShipmentCost {self.cost_type}:{self.invoice_number}>"


class ShipmentDocument(Base):
    """Documents associated with a shipment (OB, IB, invoices)."""
    __tablename__ = "shipment_documents"

    id = Column(Integer, primary_key=True, index=True)
    shipment_id = Column(Integer, ForeignKey("shipments.id"), nullable=True)  # Can be null if not yet matched

    # Document info
    document_name = Column(String(200))
    document_type = Column(String(20))  # 'OB', 'IB', 'FRET_INVOICE', 'FDDQ_INVOICE'
    pdf_path = Column(String(500))

    # Parsing status
    parsed = Column(Boolean, default=False)
    parse_error = Column(Text)

    # Extracted data (JSON for flexibility)
    extracted_data = Column(Text)  # JSON string

    # Metadata
    uploaded_at = Column(DateTime, default=datetime.utcnow)

    # Relationships
    shipment = relationship("Shipment", back_populates="documents")

    def __repr__(self):
        return f"<ShipmentDocument {self.document_name}>"


class PaymentProof(Base):
    """Payment proofs for costs."""
    __tablename__ = "payment_proofs_new"

    id = Column(Integer, primary_key=True, index=True)
    cost_id = Column(Integer, ForeignKey("shipment_costs.id"), nullable=False)

    filename = Column(String(255), nullable=False)
    file_type = Column(String(10))  # 'pdf', 'image'
    file_path = Column(String(500), nullable=False)
    uploaded_at = Column(DateTime, default=datetime.utcnow)

    # Relationships
    cost = relationship("ShipmentCost", back_populates="payment_proofs")

    def __repr__(self):
        return f"<PaymentProof {self.filename}>"


class ShipmentNote(Base):
    """Notes for shipments."""
    __tablename__ = "shipment_notes"

    id = Column(Integer, primary_key=True, index=True)
    shipment_id = Column(Integer, ForeignKey("shipments.id"), nullable=False)

    content = Column(Text, nullable=False)
    created_at = Column(DateTime, default=datetime.utcnow)
    updated_at = Column(DateTime, onupdate=datetime.utcnow)

    # Relationships
    shipment = relationship("Shipment", back_populates="notes")

    def __repr__(self):
        return f"<ShipmentNote {self.id}>"


class SyncTask(Base):
    """Tracks background sync/import tasks - persists across page reloads."""
    __tablename__ = "sync_tasks"

    id = Column(Integer, primary_key=True, index=True)
    task_type = Column(String(50))  # 'odoo_sync', 'parse', 'match'
    status = Column(String(20))  # 'pending', 'running', 'completed', 'error'

    # Progress tracking (stored in DB for persistence)
    phase = Column(String(50))  # current phase
    message = Column(String(500))  # current status message
    progress_percent = Column(Integer, default=0)

    total_items = Column(Integer, default=0)
    processed_items = Column(Integer, default=0)
    current_item = Column(String(200))

    # Detailed progress (JSON)
    progress_data = Column(Text)  # JSON with fret/fddq counts etc.

    # Results
    items_created = Column(Integer, default=0)
    items_updated = Column(Integer, default=0)
    errors_count = Column(Integer, default=0)
    error_details = Column(Text)

    # New unpaid invoices found (JSON list)
    new_unpaid = Column(Text)

    # Timing
    started_at = Column(DateTime)
    completed_at = Column(DateTime)

    def __repr__(self):
        return f"<SyncTask {self.id} - {self.status}>"


class AppSettings(Base):
    """Application settings stored in database."""
    __tablename__ = "app_settings"

    id = Column(Integer, primary_key=True, index=True)
    key = Column(String(100), unique=True, nullable=False)
    value = Column(Text)
    updated_at = Column(DateTime, onupdate=datetime.utcnow)

    def __repr__(self):
        return f"<AppSettings {self.key}>"
