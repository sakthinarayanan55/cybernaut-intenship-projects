"""Transactional business logic for vegetable listings and buyer orders."""
from decimal import Decimal

from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.utils import timezone
from django.utils.translation import gettext as _

from core.models import AuditResult, Role
from core.permissions import get_user_role
from core.services import log_status_change, notify
from market.models import Listing, ListingStatus, Order, OrderStatus
from waste.models import WasteLot

# Strict server-enforced state machine for Orders
ALLOWED_ORDER_TRANSITIONS = {
    OrderStatus.ORDERED: {OrderStatus.PAID, OrderStatus.ACCEPTED, OrderStatus.REJECTED, OrderStatus.CANCELLED},
    OrderStatus.PAID: {OrderStatus.ACCEPTED, OrderStatus.REJECTED, OrderStatus.CANCELLED, OrderStatus.REFUNDED},
    OrderStatus.ACCEPTED: {OrderStatus.CANCELLED, OrderStatus.PICKED_UP, OrderStatus.REFUNDED},
    OrderStatus.PICKED_UP: {OrderStatus.IN_TRANSIT},
    OrderStatus.IN_TRANSIT: {OrderStatus.DELIVERED},
    OrderStatus.DELIVERED: {OrderStatus.REFUNDED},
    OrderStatus.REJECTED: set(),
    OrderStatus.CANCELLED: {OrderStatus.REFUNDED},
    OrderStatus.REFUNDED: set(),
}


def sync_listing_status(listing: Listing) -> None:
    """Keep Listing.status aligned with available stock and expiry time."""
    if timezone.now() >= listing.expires_at:
        listing.status = ListingStatus.EXPIRED
    elif listing.available_qty_kg <= Decimal("0.00"):
        listing.status = ListingStatus.SOLD_OUT
    else:
        listing.status = ListingStatus.LISTED


def place_order(
    *,
    listing_id: int,
    buyer,
    qty_kg: Decimal,
    drop_area: str,
    note: str = "",
    idempotency_key: str,
) -> tuple[Order, bool]:
    """
    Atomically reserve stock and create an Order.
    Uses select_for_update() so competing requests cannot oversell stock.
    Returns (order, created_flag); if idempotency_key already exists, returns existing order.
    """
    if not idempotency_key:
        raise ValidationError(_("Missing request key. Please refresh and try again."))

    existing = Order.objects.filter(idempotency_key=idempotency_key).first()
    if existing:
        if existing.buyer_id != buyer.id:
            raise PermissionDenied(_("You do not have permission to access this record."))
        return existing, False

    if qty_kg is None or qty_kg <= Decimal("0.00"):
        raise ValidationError(_("Quantity must be greater than zero."))

    drop_area = (drop_area or "").strip()
    if not drop_area:
        raise ValidationError(_("Please enter a pickup or drop point area."))

    with transaction.atomic():
        listing = (
            Listing.objects.select_for_update()
            .select_related("vegetable", "farmer")
            .get(pk=listing_id)
        )

        # Re-check idempotency key inside lock
        existing = Order.objects.filter(idempotency_key=idempotency_key).first()
        if existing:
            return existing, False

        if listing.farmer_id == buyer.id:
            raise ValidationError(_("You cannot book your own listing."))

        if timezone.now() >= listing.expires_at or listing.status == ListingStatus.EXPIRED:
            raise ValidationError(_("This listing has already expired and cannot be booked."))

        if listing.available_qty_kg < qty_kg:
            raise ValidationError(
                _("Only %(avail)s kg is available right now.") % {"avail": listing.available_qty_kg}
            )

        unit_price = listing.price_per_kg
        total_price = (unit_price * qty_kg).quantize(Decimal("0.01"))

        listing.available_qty_kg -= qty_kg
        listing.reserved_qty_kg += qty_kg
        sync_listing_status(listing)
        listing.save(update_fields=["available_qty_kg", "reserved_qty_kg", "status", "updated_at"])

        order = Order.objects.create(
            listing=listing,
            buyer=buyer,
            qty_kg=qty_kg,
            unit_price=unit_price,
            total_price=total_price,
            drop_area=drop_area,
            note=(note or "").strip()[:255],
            status=OrderStatus.ORDERED,
            idempotency_key=idempotency_key,
        )

        log_status_change(
            actor=buyer,
            entity_type="order",
            entity_id=order.id,
            readable_ref=order.readable_id,
            old_state="",
            new_state=OrderStatus.ORDERED,
            result=AuditResult.SUCCESS,
            note=f"Booked {qty_kg} kg from {listing.readable_id}",
        )
        notify(
            listing.farmer,
            "order_placed",
            {"ref": order.readable_id, "qty": str(qty_kg)},
        )
        return order, True


def transition_order(*, order_id: int, actor, new_status: str, note: str = "") -> Order:
    """
    Validate role ownership and state transition rules, then update Order (and stock) atomically.
    On reject/cancel: returns quantity to stock if NOT expired; otherwise moves qty to WasteLot.
    """
    role = get_user_role(actor)

    with transaction.atomic():
        order = (
            Order.objects.select_for_update()
            .select_related("listing", "listing__vegetable", "listing__farmer", "buyer")
            .get(pk=order_id)
        )
        old_status = order.status
        is_farmer_owner = actor.id == order.listing.farmer_id
        is_buyer_owner = actor.id == order.buyer_id
        is_admin = role == Role.ADMIN

        if new_status in (OrderStatus.ACCEPTED, OrderStatus.REJECTED) and not (is_farmer_owner or is_admin):
            log_status_change(
                actor=actor,
                entity_type="order",
                entity_id=order.id,
                readable_ref=order.readable_id,
                old_state=old_status,
                new_state=new_status,
                result=AuditResult.DENIED,
                note="Only the listing farmer can accept or reject",
            )
            raise PermissionDenied(_("Only the farmer who owns this listing can accept or reject orders."))

        if new_status == OrderStatus.CANCELLED and not (is_buyer_owner or is_admin):
            log_status_change(
                actor=actor,
                entity_type="order",
                entity_id=order.id,
                readable_ref=order.readable_id,
                old_state=old_status,
                new_state=new_status,
                result=AuditResult.DENIED,
                note="Only the buyer can cancel this order",
            )
            raise PermissionDenied(_("Only the user who booked this order can cancel it."))

        allowed = ALLOWED_ORDER_TRANSITIONS.get(old_status, set())
        if new_status not in allowed:
            log_status_change(
                actor=actor,
                entity_type="order",
                entity_id=order.id,
                readable_ref=order.readable_id,
                old_state=old_status,
                new_state=new_status,
                result=AuditResult.FAILED,
                note="Invalid state transition blocked",
            )
            raise ValidationError(_("This status change is not allowed."))

        listing = Listing.objects.select_for_update().get(pk=order.listing_id)

        if new_status in (OrderStatus.REJECTED, OrderStatus.CANCELLED):
            listing.reserved_qty_kg = max(Decimal("0.00"), listing.reserved_qty_kg - order.qty_kg)
            if timezone.now() < listing.expires_at:
                listing.available_qty_kg += order.qty_kg
                sync_listing_status(listing)
                listing.save(update_fields=["available_qty_kg", "reserved_qty_kg", "status", "updated_at"])
            else:
                listing.status = ListingStatus.EXPIRED
                listing.save(update_fields=["reserved_qty_kg", "status", "updated_at"])
                # Expired stock must go to Waste Store, never back on sale
                WasteLot.objects.create(
                    listing=listing,
                    source="late_cancel",
                    vegetable=listing.vegetable,
                    qty_kg=order.qty_kg,
                    available_qty_kg=order.qty_kg,
                    grade_from_listing=listing.grade,
                    village_area=listing.village_area,
                    pickup_lat=listing.pickup_lat,
                    pickup_lng=listing.pickup_lng,
                    notes=f"From {order.readable_id} ({new_status} after expiry)",
                )
        elif new_status == OrderStatus.DELIVERED:
            listing.reserved_qty_kg = max(Decimal("0.00"), listing.reserved_qty_kg - order.qty_kg)
            listing.save(update_fields=["reserved_qty_kg", "updated_at"])

        order.status = new_status
        order.save(update_fields=["status", "updated_at"])

        log_status_change(
            actor=actor,
            entity_type="order",
            entity_id=order.id,
            readable_ref=order.readable_id,
            old_state=old_status,
            new_state=new_status,
            result=AuditResult.SUCCESS,
            note=note[:255],
        )

        # Notify the counterparty in bilingual format
        recipient = order.buyer if is_farmer_owner else order.listing.farmer
        status_label = dict(OrderStatus.choices).get(new_status, new_status)
        notify(
            recipient,
            "order_status",
            {"ref": order.readable_id, "status": str(status_label)},
        )
        return order
