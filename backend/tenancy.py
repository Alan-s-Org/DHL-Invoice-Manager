"""Per-user data isolation (multi-tenant mode).

Every request-scoped database session carries the logged-in user's id in
``session.info["tenant_user_id"]``. A ``do_orm_execute`` hook then adds a
``user_id = :uid`` criterion to every ORM SELECT, UPDATE and DELETE that
touches a user-owned table, and an ownership criterion (through the parent
row) to their child tables. Routes no longer need to remember to filter.

Sessions opened outside a request (background sync, schedulers, webhooks)
carry no tenant and are not filtered: they already scope by user themselves.
"""
import logging
import os

from sqlalchemy import and_, event, func, or_, select, update
from sqlalchemy.orm import Session, with_loader_criteria

from .models import (
    AwbEntry,
    DeliveryDateLog,
    FddqDocument,
    FddqInvoice,
    FretDocument,
    FretInvoice,
    InvoiceMatch,
    InvoiceNote,
    PaymentProof,
    Shipment,
    ShipmentCost,
    ShipmentNote,
    TrackedShipment,
    TrackingEvent,
    User,
)

logger = logging.getLogger("tenancy")

TENANT_KEY = "tenant_user_id"

# Tables that carry their own user_id column.
OWNED_MODELS = (FretInvoice, FddqInvoice, Shipment, TrackedShipment)

# Unique per user (see the UniqueConstraints in models.py).
UNIQUE_KEY = {
    FretInvoice: FretInvoice.invoice_number,
    FddqInvoice: FddqInvoice.invoice_number,
    Shipment: Shipment.awb_number,
    TrackedShipment: TrackedShipment.awb_number,
}


def set_tenant(session: Session, user_id):
    """Scope a session to one user (None = unscoped)."""
    if user_id is None:
        session.info.pop(TENANT_KEY, None)
    else:
        session.info[TENANT_KEY] = user_id


def _criteria(uid):
    # Every lambda names ``uid`` itself. SQLAlchemy caches lambda criteria and
    # only turns the closure variables it sees in the lambda into bound
    # parameters: a uid hidden in a helper function would be frozen at the first
    # user's value and silently reused for every later user.
    opts = [
        with_loader_criteria(model, lambda cls: cls.user_id == uid, include_aliases=True)
        for model in OWNED_MODELS
    ]
    opts += [
        with_loader_criteria(FretDocument, lambda cls: cls.fret_invoice_id.in_(
            select(FretInvoice.id).where(FretInvoice.user_id == uid)), include_aliases=True),
        with_loader_criteria(AwbEntry, lambda cls: cls.fret_document_id.in_(
            select(FretDocument.id).join(FretInvoice, FretDocument.fret_invoice_id == FretInvoice.id)
            .where(FretInvoice.user_id == uid)), include_aliases=True),
        with_loader_criteria(FddqDocument, lambda cls: cls.fddq_invoice_id.in_(
            select(FddqInvoice.id).where(FddqInvoice.user_id == uid)), include_aliases=True),
        with_loader_criteria(InvoiceMatch, lambda cls: cls.fret_invoice_id.in_(
            select(FretInvoice.id).where(FretInvoice.user_id == uid)), include_aliases=True),
        with_loader_criteria(PaymentProof, lambda cls: or_(
            and_(cls.invoice_type == "fret", cls.invoice_id.in_(
                select(FretInvoice.id).where(FretInvoice.user_id == uid))),
            and_(cls.invoice_type == "fddq", cls.invoice_id.in_(
                select(FddqInvoice.id).where(FddqInvoice.user_id == uid))),
        ), include_aliases=True),
        with_loader_criteria(InvoiceNote, lambda cls: or_(
            and_(cls.invoice_type == "fret", cls.invoice_id.in_(
                select(FretInvoice.id).where(FretInvoice.user_id == uid))),
            and_(cls.invoice_type == "fddq", cls.invoice_id.in_(
                select(FddqInvoice.id).where(FddqInvoice.user_id == uid))),
        ), include_aliases=True),
        with_loader_criteria(ShipmentCost, lambda cls: cls.shipment_id.in_(
            select(Shipment.id).where(Shipment.user_id == uid)), include_aliases=True),
        with_loader_criteria(ShipmentNote, lambda cls: cls.shipment_id.in_(
            select(Shipment.id).where(Shipment.user_id == uid)), include_aliases=True),
        with_loader_criteria(TrackingEvent, lambda cls: cls.tracked_shipment_id.in_(
            select(TrackedShipment.id).where(TrackedShipment.user_id == uid)), include_aliases=True),
        with_loader_criteria(DeliveryDateLog, lambda cls: cls.tracked_shipment_id.in_(
            select(TrackedShipment.id).where(TrackedShipment.user_id == uid)), include_aliases=True),
    ]
    return opts


@event.listens_for(Session, "do_orm_execute")
def _apply_tenant_criteria(state):
    uid = state.session.info.get(TENANT_KEY)
    if uid is None:
        return
    if not (state.is_select or state.is_update or state.is_delete):
        return
    if state.is_column_load or state.is_relationship_load:
        # Already covered: with_loader_criteria propagates to lazy loads.
        return
    state.statement = state.statement.options(*_criteria(uid))


@event.listens_for(Session, "before_flush")
def _stamp_owner_on_new_rows(session, flush_context, instances):
    """Rows created during a request belong to the requesting user.

    Without this, a row created without an explicit user_id would be saved
    with NULL and immediately vanish from that user's own filtered reads.
    """
    uid = session.info.get(TENANT_KEY)
    if uid is None:
        return
    for obj in session.new:
        if isinstance(obj, OWNED_MODELS) and obj.user_id is None:
            obj.user_id = uid


def adopt_unowned_rows(db: Session) -> dict:
    """Give rows created before multi-tenancy (user_id NULL) an owner.

    Once every read is filtered by user, rows with no owner would disappear
    from the app. When there is exactly one user, they are obviously theirs.
    With several users, LEGACY_DATA_OWNER_EMAIL names the owner; without it
    the rows are left untouched and a warning is logged.
    """
    owner_email = (os.getenv("LEGACY_DATA_OWNER_EMAIL") or "").strip()
    if owner_email:
        owner = db.query(User).filter(User.email == owner_email).first()
    else:
        users = db.query(User).limit(2).all()
        owner = users[0] if len(users) == 1 else None

    counts = {}
    pending = {
        model.__tablename__: db.query(model).filter(model.user_id.is_(None)).count()
        for model in OWNED_MODELS
    }
    if not any(pending.values()):
        return counts

    if owner is None:
        logger.warning(
            "[TENANCY] %s rows have no owner and stay hidden. "
            "Set LEGACY_DATA_OWNER_EMAIL to assign them.",
            pending,
        )
        return counts

    for model in OWNED_MODELS:
        if not pending[model.__tablename__]:
            continue
        # Skip rows the owner already has under the same unique key: they are
        # duplicates from the old sync bug and would break the constraint.
        key = UNIQUE_KEY[model]
        already_owned = select(key).where(model.user_id == owner.id)
        # Unowned duplicates of one another: adopt only the oldest copy.
        first_copy = (
            select(func.min(model.id)).where(model.user_id.is_(None)).group_by(key)
        )
        result = db.execute(
            update(model)
            .where(
                model.user_id.is_(None),
                key.not_in(already_owned),
                model.id.in_(first_copy),
            )
            .values(user_id=owner.id)
            .execution_options(synchronize_session=False)
        )
        counts[model.__tablename__] = result.rowcount
    db.commit()
    logger.info("[TENANCY] Assigned unowned rows to %s: %s", owner.email, counts)
    return counts
