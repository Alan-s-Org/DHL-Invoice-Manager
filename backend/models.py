"""SQLAlchemy models for DHL Invoice Matcher."""
from datetime import datetime, timezone
from decimal import Decimal
from sqlalchemy import (
    Column, Integer, String, Date, DateTime, Boolean,
    ForeignKey, Numeric, Text, Index, UniqueConstraint
)
from sqlalchemy.orm import relationship
from .database import Base


def utc_now():
    """Return current UTC time as timezone-aware datetime."""
    return datetime.now(timezone.utc)


# ============== USER MODEL ==============

class User(Base):
    """User account for multi-tenant support."""
    __tablename__ = "users"

    id = Column(Integer, primary_key=True, index=True)
    email = Column(String(255), unique=True, nullable=False, index=True)

    # Odoo connection info
    odoo_url = Column(String(500), nullable=False)  # https://mycompany.odoo.com
    odoo_db = Column(String(100))  # Database name (optional, some Odoo instances auto-detect)
    odoo_username = Column(String(255), nullable=False)
    odoo_password_encrypted = Column(String(500), nullable=False)  # Encrypted password

    # User info (from Odoo or custom)
    display_name = Column(String(255))
    company_name = Column(String(255))

    # Account status
    is_active = Column(Boolean, default=True)
    is_verified = Column(Boolean, default=False)  # Set True after first successful Odoo auth

    # Tracking API keys (optional per-user override)
    ship24_api_key = Column(String(255))
    dhl_api_key = Column(String(255))
    dhl_api_secret = Column(String(255))

    # Settings
    default_origin = Column(String(10), default="SBH")  # Default origin for shipments

    # Timestamps
    created_at = Column(DateTime, default=utc_now)
    last_login_at = Column(DateTime)
    updated_at = Column(DateTime, onupdate=utc_now)

    # Relationships
    fret_invoices = relationship("FretInvoice", back_populates="user", cascade="all, delete-orphan")
    fddq_invoices = relationship("FddqInvoice", back_populates="user", cascade="all, delete-orphan")
    shipments = relationship("Shipment", back_populates="user", cascade="all, delete-orphan")
    tracked_shipments = relationship("TrackedShipment", back_populates="user", cascade="all, delete-orphan")
    sync_logs = relationship("SyncLog", back_populates="user", cascade="all, delete-orphan")
    push_subscriptions = relationship("PushSubscription", back_populates="user", cascade="all, delete-orphan")

    def __repr__(self):
        return f"<User {self.email}>"


class Seer(Base):
    """Seer (observateur) : compte en lecture avec permissions granulaires.

    Represente a la fois la demande d'acces et le compte accorde :
    - status 'pending'  : demande en attente de decision admin
    - status 'approved' : acces actif (selon permissions/expiration)
    - status 'refused'  : demande refusee
    - status 'revoked'  : acces retire par l'admin
    """
    __tablename__ = "seers"

    id = Column(Integer, primary_key=True, index=True)
    # Owner whose data the seer can view. NULL while the request is not yet
    # claimed by an owner (visible to every owner in that case).
    owner_user_id = Column(Integer, ForeignKey("users.id"), nullable=True, index=True)

    email = Column(String(255), unique=True, nullable=False, index=True)
    name = Column(String(200))
    password_hash = Column(String(300), nullable=False)
    message = Column(Text)  # Message joint a la demande

    status = Column(String(20), default="pending", nullable=False, index=True)
    permissions = Column(Text)  # JSON: {"sections": [...], "actions": [...]}
    expires_at = Column(DateTime)  # NULL = pas d'expiration
    refusal_reason = Column(String(500))

    last_login_at = Column(DateTime)
    login_count = Column(Integer, default=0)

    created_at = Column(DateTime, default=utc_now)
    decided_at = Column(DateTime)  # Date de la derniere decision (approve/refuse/revoke)
    updated_at = Column(DateTime, onupdate=utc_now)

    owner = relationship("User", foreign_keys=[owner_user_id])
    sessions = relationship("SeerSession", back_populates="seer", cascade="all, delete-orphan")

    __table_args__ = (
        Index('ix_seers_owner_status', 'owner_user_id', 'status'),
    )

    def __repr__(self):
        return f"<Seer {self.email} ({self.status})>"


class SeerSession(Base):
    """Sessions des comptes seer (separees des sessions utilisateur)."""
    __tablename__ = "seer_sessions"

    id = Column(Integer, primary_key=True, index=True)
    seer_id = Column(Integer, ForeignKey("seers.id"), nullable=False, index=True)
    token = Column(String(100), unique=True, nullable=False, index=True)
    expires_at = Column(DateTime, nullable=False)
    user_agent = Column(String(500))
    ip_address = Column(String(50))
    created_at = Column(DateTime, default=utc_now)
    last_seen_at = Column(DateTime)

    seer = relationship("Seer", back_populates="sessions")

    def __repr__(self):
        return f"<SeerSession {self.id} seer={self.seer_id}>"


class SeerAuditLog(Base):
    """Journal des actions liees aux seers (decisions admin, connexions...).

    seer_id is a plain integer (no FK) plus copied email so history survives
    seer deletion.
    """
    __tablename__ = "seer_audit_logs"

    id = Column(Integer, primary_key=True, index=True)
    owner_user_id = Column(Integer, index=True)  # Admin account concerned (no FK: keep history)
    seer_id = Column(Integer, index=True)
    seer_email = Column(String(255))
    actor = Column(String(255))       # Email de l'auteur de l'action
    actor_type = Column(String(20))   # 'admin' | 'seer' | 'system'
    action = Column(String(50), nullable=False)
    details = Column(Text)            # JSON
    created_at = Column(DateTime, default=utc_now, index=True)

    def __repr__(self):
        return f"<SeerAuditLog {self.action} seer={self.seer_email}>"


class UserSession(Base):
    """User sessions for authentication."""
    __tablename__ = "user_sessions"

    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=True)  # NULL for legacy single-user sessions
    token = Column(String(100), unique=True, nullable=False, index=True)
    expires_at = Column(DateTime, nullable=False)
    user_agent = Column(String(500))
    ip_address = Column(String(50))
    created_at = Column(DateTime, default=utc_now)

    user = relationship("User")

    def __repr__(self):
        return f"<UserSession {self.id} user={self.user_id}>"


class FretInvoice(Base):
    """Factures FRET (transport) - format DHL25-xx-xxx or RDHL (credit notes/avoirs)."""
    __tablename__ = "fret_invoices"

    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=True, index=True)  # nullable for migration
    invoice_number = Column(String(50), nullable=False, index=True)  # Unique per user now
    sequence_number = Column(String(50), index=True)  # ex: SBHR000009080 - links to OB
    invoice_date = Column(Date)
    due_date = Column(Date)
    amount = Column(Numeric(10, 2))  # Total TTC in EUR (positive, even for credit notes/avoirs RDHL)
    amount_usd = Column(Numeric(10, 2))  # Original amount in USD (from OB)
    amount_untaxed = Column(Numeric(10, 2))  # Total HT
    amount_tax = Column(Numeric(10, 2))  # TVA
    exchange_rate = Column(Numeric(10, 6))  # EUR/USD rate used for conversion
    currency = Column(String(3), default="EUR")
    odoo_status = Column(String(20))  # Status from Odoo (paid/unpaid/overdue)
    status = Column(String(20))  # Computed status (can be overridden by payment proof)
    odoo_id = Column(Integer)
    access_token = Column(String(100))  # Odoo portal access token for payment URL
    is_credit_note = Column(Boolean, default=False)  # True for RDHL invoices (avoirs)
    pdf_path = Column(String(500))
    partner_name = Column(String(200))  # Client name
    shipment_count = Column(Integer)  # Number of shipments in this invoice
    total_weight_kg = Column(Numeric(10, 2))  # Total weight in kg
    created_at = Column(DateTime, default=utc_now)
    updated_at = Column(DateTime, onupdate=utc_now)

    # Relationships
    user = relationship("User", back_populates="fret_invoices")
    documents = relationship("FretDocument", back_populates="fret_invoice", cascade="all, delete-orphan")
    matches = relationship("InvoiceMatch", back_populates="fret_invoice", cascade="all, delete-orphan")

    __table_args__ = (
        UniqueConstraint('user_id', 'invoice_number', name='uq_fret_user_invoice'),
        Index('ix_fret_user_status', 'user_id', 'status'),
    )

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
    created_at = Column(DateTime, default=utc_now)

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
    weight = Column(Numeric(10, 2))  # Weight in KG (converted from LBS)
    weight_lbs = Column(Numeric(10, 2))  # Original weight in LBS from PDF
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
    created_at = Column(DateTime, default=utc_now)

    # Relationships
    fret_document = relationship("FretDocument", back_populates="awb_entries")

    def __repr__(self):
        return f"<AwbEntry {self.awb_number}>"


class FddqInvoice(Base):
    """Factures FDDQ (droit de quai) - format FDDQ26-xxxxx."""
    __tablename__ = "fddq_invoices"

    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=True, index=True)  # nullable for migration
    invoice_number = Column(String(50), nullable=False, index=True)  # Unique per user now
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
    access_token = Column(String(100))  # Odoo portal access token for payment URL
    pdf_path = Column(String(500))
    standalone = Column(Boolean, default=False)  # DDQ seule, sans facture FRET attendue
    # External FRET tracking (when freight is paid elsewhere)
    external_fret_amount = Column(Numeric(10, 2))  # Montant FRET externe
    external_fret_currency = Column(String(3), default="EUR")  # Devise du FRET externe
    origin_override = Column(String(10))  # Override origin (e.g., "MIL")
    destination_override = Column(String(10))  # Override destination (e.g., "SBH")
    created_at = Column(DateTime, default=utc_now)
    updated_at = Column(DateTime, onupdate=utc_now)

    # Relationships
    user = relationship("User", back_populates="fddq_invoices")
    matches = relationship("InvoiceMatch", back_populates="fddq_invoice", cascade="all, delete-orphan")
    documents = relationship("FddqDocument", back_populates="fddq_invoice", cascade="all, delete-orphan")

    __table_args__ = (
        UniqueConstraint('user_id', 'invoice_number', name='uq_fddq_user_invoice'),
        Index('ix_fddq_user_status', 'user_id', 'status'),
    )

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
    created_at = Column(DateTime, default=utc_now)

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
    matched_at = Column(DateTime, default=utc_now)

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
    user_id = Column(Integer, ForeignKey("users.id"), nullable=True, index=True)  # nullable for migration
    started_at = Column(DateTime, default=utc_now)
    completed_at = Column(DateTime)
    status = Column(String(20))  # success, error, in_progress
    fret_synced = Column(Integer, default=0)
    fddq_synced = Column(Integer, default=0)
    new_matches = Column(Integer, default=0)
    error_message = Column(Text)

    user = relationship("User", back_populates="sync_logs")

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
    uploaded_at = Column(DateTime, default=utc_now)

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
    created_at = Column(DateTime, default=utc_now)
    updated_at = Column(DateTime, onupdate=utc_now)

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
    user_id = Column(Integer, ForeignKey("users.id"), nullable=True, index=True)  # nullable for migration
    awb_number = Column(String(20), nullable=False, index=True)  # Unique per user now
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
    weight_kg = Column(Numeric(10, 2))  # Weight in KG (converted from LBS)
    weight_lbs = Column(Numeric(10, 2))  # Original weight in LBS from PDF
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

    # For outgoing: quote amount charged to client (USD)
    quote_amount_usd = Column(Numeric(10, 2))

    # Declared/insured value (from shipping receipt)
    declared_value_usd = Column(Numeric(10, 2))

    # Metadata
    created_at = Column(DateTime, default=utc_now)
    updated_at = Column(DateTime, onupdate=utc_now)

    # Relationships
    user = relationship("User", back_populates="shipments")
    costs = relationship("ShipmentCost", back_populates="shipment", cascade="all, delete-orphan")
    notes = relationship("ShipmentNote", back_populates="shipment", cascade="all, delete-orphan")

    __table_args__ = (
        UniqueConstraint('user_id', 'awb_number', name='uq_shipment_user_awb'),
        Index('ix_shipment_user_direction', 'user_id', 'direction'),
    )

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

    created_at = Column(DateTime, default=utc_now)
    updated_at = Column(DateTime, onupdate=utc_now)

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
    created_at = Column(DateTime, default=utc_now)
    updated_at = Column(DateTime, onupdate=utc_now)

    shipment = relationship("Shipment", back_populates="notes")

    def __repr__(self):
        return f"<ShipmentNote {self.id}>"


class SyncTask(Base):
    """Background sync task - persists across page reloads."""
    __tablename__ = "sync_tasks"

    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=True, index=True)  # nullable for migration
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
    started_at = Column(DateTime, default=utc_now)
    completed_at = Column(DateTime)

    def __repr__(self):
        return f"<SyncTask {self.id} - {self.status}>"


class AppSetting(Base):
    """Application settings."""
    __tablename__ = "app_settings"

    id = Column(Integer, primary_key=True, index=True)
    key = Column(String(100), unique=True, nullable=False)
    value = Column(Text)
    updated_at = Column(DateTime, onupdate=utc_now)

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
    created_at = Column(DateTime, default=utc_now)

    __table_args__ = (
        Index('ix_parsing_errors_type_date', 'document_type', 'created_at'),
        Index('ix_parsing_errors_resolved', 'resolved'),
    )

    def __repr__(self):
        return f"<ParsingError {self.id} - {self.document_type}: {self.error_type}>"


# ============== TRACKING MODELS ==============

class TrackedShipment(Base):
    """
    Manually tracked shipments - AWBs entered by user for tracking.
    These are tracked via DHL API before invoices are received.
    """
    __tablename__ = "tracked_shipments"

    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=True, index=True)  # nullable for migration
    awb_number = Column(String(20), nullable=False, index=True)  # Unique per user now

    # Type: incoming (fournisseur -> nous) or outgoing (nous -> client)
    shipment_type = Column(String(20), nullable=False)  # 'incoming' or 'outgoing'

    # Custom label for identification
    label = Column(String(200))  # Ex: "Commande Apple MacBook" or "Envoi client Dupont"

    # For outgoing: quote amount in USD
    quote_amount_usd = Column(Numeric(10, 2))

    # Counterpart info
    # Incoming: supplier who sent the package
    # Outgoing: customer receiving the package
    counterpart_name = Column(String(200))

    # Tracking status from DHL
    tracking_status = Column(String(50), default="pending")  # pending, in_transit, out_for_delivery, delivered, exception
    tracking_status_detail = Column(String(200))  # Detailed status message
    tracking_location = Column(String(200))  # Current location

    # Dates
    ship_date = Column(Date)  # Date shipped
    estimated_delivery = Column(Date)  # Estimated delivery from DHL
    actual_delivery = Column(DateTime)  # Actual delivery timestamp

    # Origin/Destination
    origin = Column(String(10))
    origin_city = Column(String(100))
    destination = Column(String(10))
    destination_city = Column(String(100))

    # Shipper info (from receipt or tracking)
    shipper_name = Column(String(200))
    shipper_address = Column(Text)
    shipper_city = Column(String(100))
    shipper_country = Column(String(100))

    # Consignee info (from receipt or tracking)
    consignee_name = Column(String(200))
    consignee_address = Column(Text)
    consignee_city = Column(String(100))
    consignee_country = Column(String(100))

    # Package info from tracking
    pieces = Column(Integer)
    weight_kg = Column(Numeric(10, 2))  # Weight in KG (converted from LBS)
    weight_lbs = Column(Numeric(10, 2))  # Original weight in LBS from PDF
    service_type = Column(String(50))

    # Invoice association status
    fddq_invoice_id = Column(Integer, ForeignKey("fddq_invoices.id"))
    fret_invoice_id = Column(Integer, ForeignKey("fret_invoices.id"))
    fddq_matched_at = Column(DateTime)  # When FDDQ was auto-matched
    fret_matched_at = Column(DateTime)  # When FRET was auto-matched

    # API tracking
    last_tracking_check = Column(DateTime)
    tracking_error = Column(String(500))  # Last error from DHL API
    ship24_tracker_id = Column(String(100))  # Ship24 tracker ID for management

    # Receipt PDF for outgoing shipments (DHL shipping receipt)
    receipt_pdf_path = Column(String(500))  # Path to uploaded DHL receipt PDF

    # Auto-link to unified Shipment record
    shipment_id = Column(Integer, ForeignKey("shipments.id"))

    # Metadata
    is_active = Column(Boolean, default=True)  # Set to False when fully processed
    created_at = Column(DateTime, default=utc_now)
    updated_at = Column(DateTime, onupdate=utc_now)

    # Relationships
    user = relationship("User", back_populates="tracked_shipments")
    events = relationship("TrackingEvent", back_populates="tracked_shipment", cascade="all, delete-orphan", order_by="TrackingEvent.event_timestamp.desc()")
    delivery_date_logs = relationship("DeliveryDateLog", back_populates="tracked_shipment", cascade="all, delete-orphan", order_by="DeliveryDateLog.recorded_at.asc()")
    fddq_invoice = relationship("FddqInvoice", foreign_keys=[fddq_invoice_id])
    fret_invoice = relationship("FretInvoice", foreign_keys=[fret_invoice_id])
    shipment = relationship("Shipment", foreign_keys=[shipment_id])

    __table_args__ = (
        UniqueConstraint('user_id', 'awb_number', name='uq_tracked_user_awb'),
        Index('ix_tracked_user_active', 'user_id', 'is_active'),
    )

    def __repr__(self):
        return f"<TrackedShipment AWB:{self.awb_number} ({self.shipment_type})>"


class TrackingEvent(Base):
    """Individual tracking events from DHL API."""
    __tablename__ = "tracking_events"

    id = Column(Integer, primary_key=True, index=True)
    tracked_shipment_id = Column(Integer, ForeignKey("tracked_shipments.id"), nullable=False)

    # Event details
    event_timestamp = Column(DateTime, nullable=False)
    status_code = Column(Text)  # DHL/Ship24 status code (can be long like "delivery_out_for_delivery")
    status = Column(Text)  # Human readable status (Ship24 can return very long texts)
    description = Column(Text)  # Detailed description

    # Location
    location = Column(String(200))
    location_code = Column(String(10))

    # Raw data from API (for debugging)
    raw_data = Column(Text)  # JSON string

    created_at = Column(DateTime, default=utc_now)

    # Relationships
    tracked_shipment = relationship("TrackedShipment", back_populates="events")

    def __repr__(self):
        return f"<TrackingEvent {self.event_timestamp}: {self.status}>"


class DeliveryDateLog(Base):
    """Log of estimated delivery date changes — proof that DHL keeps pushing dates."""
    __tablename__ = "delivery_date_logs"

    id = Column(Integer, primary_key=True, index=True)
    tracked_shipment_id = Column(Integer, ForeignKey("tracked_shipments.id"), nullable=False)

    previous_date = Column(Date, nullable=True)   # NULL for the first recorded date
    new_date = Column(Date, nullable=False)
    source = Column(String(50))  # 'dhl_api', 'ship24_api', 'receipt_pdf', 'manual'
    recorded_at = Column(DateTime, default=utc_now, nullable=False)

    tracked_shipment = relationship("TrackedShipment", back_populates="delivery_date_logs")

    def __repr__(self):
        return f"<DeliveryDateLog {self.previous_date} -> {self.new_date}>"


# ============== PUSH NOTIFICATION MODELS ==============

class PushSubscription(Base):
    """Web Push notification subscriptions."""
    __tablename__ = "push_subscriptions"

    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=True, index=True)  # nullable for migration
    endpoint = Column(String(500), nullable=False, index=True)  # Unique per user now
    p256dh_key = Column(String(200), nullable=False)
    auth_key = Column(String(100), nullable=False)
    user_agent = Column(String(300))
    is_active = Column(Boolean, default=True)
    created_at = Column(DateTime, default=utc_now)
    last_used_at = Column(DateTime)

    user = relationship("User", back_populates="push_subscriptions")

    __table_args__ = (
        UniqueConstraint('user_id', 'endpoint', name='uq_push_user_endpoint'),
    )

    def __repr__(self):
        return f"<PushSubscription {self.id} - active:{self.is_active}>"
