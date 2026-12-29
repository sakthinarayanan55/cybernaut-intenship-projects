"""Transactional business logic for auto-expiry, waste sorting, feed requests, and manure orders."""
from decimal import Decimal

from django.core.exceptions import PermissionDenied, ValidationError
from django.db import IntegrityError, transaction
from django.utils import timezone
from django.utils.translation import gettext as _

from core.models import AuditResult, Role
from core.permissions import get_user_role
from core.services import log_status_change, notify
from market.models import Listing, ListingStatus, OrderStatus
from waste.models import (
    FarmRequest,
    FarmRequestStatus,
    ManureListing,
    ManureOrder,
    WasteDisposition,
    WasteLot,
    WasteStatus,
)

VALID_ANIMALS = {"poultry", "goat", "cattle", "duck", "fish"}

ALLOWED_FARM_REQUEST_TRANSITIONS = {
    FarmRequestStatus.REQUESTED: {
        FarmRequestStatus.APPROVED,
        FarmRequestStatus.REJECTED,
        FarmRequestStatus.CANCELLED,
    },
    FarmRequestStatus.APPROVED: {
        FarmRequestStatus.CANCELLED,
        FarmRequestStatus.IN_TRANSIT,
    },
    FarmRequestStatus.IN_TRANSIT: {FarmRequestStatus.RECEIVED},
    FarmRequestStatus.RECEIVED: set(),
    FarmRequestStatus.REJECTED: set(),
    FarmRequestStatus.CANCELLED: set(),
}

ALLOWED_MANURE_TRANSITIONS = {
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


def expire_overdue_listings() -> int:
    """
    Idempotent auto-expiry check (safe on Vercel serverless without background workers).
    Moves ONLY unsold (available_qty_kg) quantity into WasteLot. Sold/reserved stock is untouched.
    """
    now = timezone.now()
    overdue_ids = list(
        Listing.objects.filter(expires_at__lte=now, waste_moved=False)
        .values_list("id", flat=True)[:100]
    )
    moved_count = 0

    for listing_id in overdue_ids:
        try:
            with transaction.atomic():
                listing = (
                    Listing.objects.select_for_update()
                    .select_related("vegetable", "farmer")
                    .filter(pk=listing_id, waste_moved=False, expires_at__lte=now)
                    .first()
                )
                if not listing:
                    continue

                unsold_qty = listing.available_qty_kg
                if unsold_qty > Decimal("0.00"):
                    lot = WasteLot.objects.create(
                        listing=listing,
                        source="expiry",
                        vegetable=listing.vegetable,
                        qty_kg=unsold_qty,
                        available_qty_kg=unsold_qty,
                        reserved_qty_kg=Decimal("0.00"),
                        grade_from_listing=listing.grade,
                        disposition=WasteDisposition.UNSORTED,
                        village_area=listing.village_area,
                        pickup_lat=listing.pickup_lat,
                        pickup_lng=listing.pickup_lng,
                        status=WasteStatus.IN_STORE,
                        notes=f"Auto-expired from {listing.readable_id}",
                    )
                    moved_count += 1
                    log_status_change(
                        actor=None,
                        entity_type="waste_lot",
                        entity_id=lot.id,
                        readable_ref=lot.readable_id,
                        old_state="listing:listed",
                        new_state=WasteStatus.IN_STORE,
                        result=AuditResult.SUCCESS,
                        note=f"Moved {unsold_qty} kg unsold from {listing.readable_id}",
                    )
                    notify(
                        listing.farmer,
                        "listing_expired",
                        {"ref": listing.readable_id, "qty": str(unsold_qty)},
                    )

                listing.available_qty_kg = Decimal("0.00")
                listing.waste_moved = True
                listing.status = ListingStatus.EXPIRED
                listing.save(update_fields=["available_qty_kg", "waste_moved", "status", "updated_at"])
        except IntegrityError:
            # Protected by DB unique_expiry_waste_per_listing constraint if two requests race
            continue

    return moved_count


def sort_waste_lot(
    *,
    lot_id: int,
    actor,
    disposition: str,
    suitable_animals: list[str] | None = None,
    mark_composted: bool = False,
    note: str = "",
) -> WasteLot:
    """Waste Manager sorts an unsorted lot as Feed-safe (with animal types) or Compost only."""
    role = get_user_role(actor)
    if role not in (Role.WASTE_MANAGER, Role.ADMIN):
        raise PermissionDenied(_("Only Wastage Managers can sort wastage lots."))

    if disposition not in (WasteDisposition.FEED_SAFE, WasteDisposition.COMPOST_ONLY):
        raise ValidationError(_("Please choose Feed-safe or Compost only."))

    with transaction.atomic():
        lot = WasteLot.objects.select_for_update().get(pk=lot_id)
        old_state = f"{lot.disposition}:{lot.status}"

        if lot.status == WasteStatus.COMPOSTED:
            raise ValidationError(_("This lot is already composted."))

        if disposition == WasteDisposition.FEED_SAFE:
            animals = sorted({a for a in (suitable_animals or []) if a in VALID_ANIMALS})
            if not animals:
                raise ValidationError(_("Select at least one suitable animal type for feed-safe lots."))
            lot.disposition = WasteDisposition.FEED_SAFE
            lot.suitable_animals = ",".join(animals)
            lot.status = WasteStatus.SORTED
        else:
            if lot.reserved_qty_kg > Decimal("0.00"):
                raise ValidationError(_("Cannot mark a lot with active reserved requests as compost only."))
            lot.disposition = WasteDisposition.COMPOST_ONLY
            lot.suitable_animals = ""
            lot.status = WasteStatus.COMPOSTED if mark_composted else WasteStatus.SORTED

        lot.sorted_by = actor
        lot.sorted_at = timezone.now()
        if note:
            lot.notes = note.strip()[:255]
        lot.save()

        log_status_change(
            actor=actor,
            entity_type="waste_lot",
            entity_id=lot.id,
            readable_ref=lot.readable_id,
            old_state=old_state,
            new_state=f"{lot.disposition}:{lot.status}",
            result=AuditResult.SUCCESS,
            note=f"Animals={lot.suitable_animals or 'none'}",
        )
        return lot


def request_waste_feed(
    *,
    lot_id: int,
    requester,
    qty_kg: Decimal,
    drop_area: str,
    note: str = "",
    idempotency_key: str,
) -> tuple[FarmRequest, bool]:
    """
    Request/order quantity from a FEED-SAFE waste lot.
    Compost-only and unsorted lots are strictly blocked on the server.
    """
    if not idempotency_key:
        raise ValidationError(_("Missing request key. Please refresh and try again."))

    existing = FarmRequest.objects.filter(idempotency_key=idempotency_key).first()
    if existing:
        if existing.farm_owner_id != requester.id:
            raise PermissionDenied(_("You do not have permission to access this record."))
        return existing, False

    if qty_kg is None or qty_kg <= Decimal("0.00"):
        raise ValidationError(_("Quantity must be greater than zero."))

    drop_area = (drop_area or "").strip()
    if not drop_area:
        raise ValidationError(_("Please enter a delivery / farm area."))

    with transaction.atomic():
        lot = WasteLot.objects.select_for_update().select_related("vegetable").get(pk=lot_id)

        if lot.disposition != WasteDisposition.FEED_SAFE:
            log_status_change(
                actor=requester,
                entity_type="waste_lot",
                entity_id=lot.id,
                readable_ref=lot.readable_id,
                old_state=lot.disposition,
                new_state="request_blocked",
                result=AuditResult.DENIED,
                note="Tried to request non-feed-safe lot",
            )
            raise ValidationError(_("Only Feed-safe wastage lots can be requested for animal feed."))

        if lot.status == WasteStatus.COMPOSTED:
            raise ValidationError(_("Composted lots cannot be requested."))

        if lot.available_qty_kg < qty_kg:
            raise ValidationError(
                _("Only %(avail)s kg is available right now.") % {"avail": lot.available_qty_kg}
            )

        lot.available_qty_kg -= qty_kg
        lot.reserved_qty_kg += qty_kg
        lot.status = WasteStatus.REQUESTED
        lot.save(update_fields=["available_qty_kg", "reserved_qty_kg", "status", "updated_at"])

        req = FarmRequest.objects.create(
            waste_lot=lot,
            farm_owner=requester,
            qty_kg=qty_kg,
            drop_area=drop_area,
            note=(note or "").strip()[:255],
            status=FarmRequestStatus.REQUESTED,
            idempotency_key=idempotency_key,
        )
        log_status_change(
            actor=requester,
            entity_type="farm_request",
            entity_id=req.id,
            readable_ref=req.readable_id,
            old_state="",
            new_state=FarmRequestStatus.REQUESTED,
            result=AuditResult.SUCCESS,
            note=f"Requested {qty_kg} kg from {lot.readable_id}",
        )
        return req, True


def transition_farm_request(*, req_id: int, actor, new_status: str) -> FarmRequest:
    """Approve/Reject (Waste Manager/Admin) or Cancel (Requester/Admin) a waste feed request."""
    role = get_user_role(actor)

    with transaction.atomic():
        req = FarmRequest.objects.select_for_update().select_related("waste_lot", "farm_owner").get(pk=req_id)
        old_status = req.status
        is_manager = role in (Role.WASTE_MANAGER, Role.ADMIN)
        is_requester = actor.id == req.farm_owner_id

        if new_status in (FarmRequestStatus.APPROVED, FarmRequestStatus.REJECTED) and not is_manager:
            raise PermissionDenied(_("Only Wastage Managers can approve or reject feed requests."))
        if new_status == FarmRequestStatus.CANCELLED and not (is_requester or is_manager):
            raise PermissionDenied(_("Only the requester can cancel this request."))

        if new_status not in ALLOWED_FARM_REQUEST_TRANSITIONS.get(old_status, set()):
            raise ValidationError(_("This status change is not allowed."))

        lot = WasteLot.objects.select_for_update().get(pk=req.waste_lot_id)
        if new_status in (FarmRequestStatus.REJECTED, FarmRequestStatus.CANCELLED):
            lot.reserved_qty_kg = max(Decimal("0.00"), lot.reserved_qty_kg - req.qty_kg)
            lot.available_qty_kg += req.qty_kg
            lot.status = WasteStatus.SORTED if lot.reserved_qty_kg == Decimal("0.00") else WasteStatus.REQUESTED
            lot.save(update_fields=["available_qty_kg", "reserved_qty_kg", "status", "updated_at"])
        elif new_status == FarmRequestStatus.APPROVED:
            req.approved_by = actor
            lot.status = WasteStatus.APPROVED
            lot.save(update_fields=["status", "updated_at"])
        elif new_status == FarmRequestStatus.RECEIVED:
            lot.reserved_qty_kg = max(Decimal("0.00"), lot.reserved_qty_kg - req.qty_kg)
            lot.status = WasteStatus.RECEIVED
            lot.save(update_fields=["reserved_qty_kg", "status", "updated_at"])

        req.status = new_status
        req.save(update_fields=["status", "approved_by", "updated_at"])

        log_status_change(
            actor=actor,
            entity_type="farm_request",
            entity_id=req.id,
            readable_ref=req.readable_id,
            old_state=old_status,
            new_state=new_status,
            result=AuditResult.SUCCESS,
        )
        notify(
            req.farm_owner,
            "farm_request_status",
            {"ref": req.readable_id, "status": str(dict(FarmRequestStatus.choices).get(new_status, new_status))},
        )
        return req


def place_manure_order(
    *,
    manure_listing_id: int,
    buyer,
    qty_kg: Decimal,
    drop_area: str,
    note: str = "",
    idempotency_key: str,
) -> tuple[ManureOrder, bool]:
    """Atomically reserve stock and create a ManureOrder."""
    if not idempotency_key:
        raise ValidationError(_("Missing request key. Please refresh and try again."))

    existing = ManureOrder.objects.filter(idempotency_key=idempotency_key).first()
    if existing:
        if existing.farmer_buyer_id != buyer.id:
            raise PermissionDenied(_("You do not have permission to access this record."))
        return existing, False

    if qty_kg is None or qty_kg <= Decimal("0.00"):
        raise ValidationError(_("Quantity must be greater than zero."))

    drop_area = (drop_area or "").strip()
    if not drop_area:
        raise ValidationError(_("Please enter a delivery / pickup point area."))

    with transaction.atomic():
        listing = ManureListing.objects.select_for_update().select_related("farm_owner").get(pk=manure_listing_id)
        if listing.farm_owner_id == buyer.id:
            raise ValidationError(_("You cannot order your own manure listing."))
        if not listing.is_active:
            raise ValidationError(_("This manure listing is no longer active."))
        if listing.available_qty_kg < qty_kg:
            raise ValidationError(
                _("Only %(avail)s kg is available right now.") % {"avail": listing.available_qty_kg}
            )

        total_price = (listing.price_per_kg * qty_kg).quantize(Decimal("0.01"))
        listing.available_qty_kg -= qty_kg
        listing.reserved_qty_kg += qty_kg
        listing.save(update_fields=["available_qty_kg", "reserved_qty_kg", "updated_at"])

        order = ManureOrder.objects.create(
            manure_listing=listing,
            farmer_buyer=buyer,
            qty_kg=qty_kg,
            unit_price=listing.price_per_kg,
            total_price=total_price,
            drop_area=drop_area,
            note=(note or "").strip()[:255],
            status=OrderStatus.ORDERED,
            idempotency_key=idempotency_key,
        )
        log_status_change(
            actor=buyer,
            entity_type="manure_order",
            entity_id=order.id,
            readable_ref=order.readable_id,
            old_state="",
            new_state=OrderStatus.ORDERED,
            result=AuditResult.SUCCESS,
            note=f"Ordered {qty_kg} kg from {listing.readable_id}",
        )
        notify(
            listing.farm_owner,
            "manure_order_status",
            {"ref": order.readable_id, "status": str(_("Ordered"))},
        )
        return order, True


def transition_manure_order(*, order_id: int, actor, new_status: str) -> ManureOrder:
    """Accept/Reject (Farm Owner/Admin) or Cancel (Buyer/Admin) a manure order."""
    role = get_user_role(actor)

    with transaction.atomic():
        order = (
            ManureOrder.objects.select_for_update()
            .select_related("manure_listing", "manure_listing__farm_owner", "farmer_buyer")
            .get(pk=order_id)
        )
        old_status = order.status
        is_seller = actor.id == order.manure_listing.farm_owner_id
        is_buyer = actor.id == order.farmer_buyer_id
        is_admin = role == Role.ADMIN

        if new_status in (OrderStatus.ACCEPTED, OrderStatus.REJECTED) and not (is_seller or is_admin):
            raise PermissionDenied(_("Only the farm owner can accept or reject manure orders."))
        if new_status == OrderStatus.CANCELLED and not (is_buyer or is_admin):
            raise PermissionDenied(_("Only the buyer can cancel this manure order."))

        if new_status not in ALLOWED_MANURE_TRANSITIONS.get(old_status, set()):
            raise ValidationError(_("This status change is not allowed."))

        listing = ManureListing.objects.select_for_update().get(pk=order.manure_listing_id)
        if new_status in (OrderStatus.REJECTED, OrderStatus.CANCELLED):
            listing.reserved_qty_kg = max(Decimal("0.00"), listing.reserved_qty_kg - order.qty_kg)
            listing.available_qty_kg += order.qty_kg
            listing.save(update_fields=["available_qty_kg", "reserved_qty_kg", "updated_at"])
        elif new_status == OrderStatus.DELIVERED:
            listing.reserved_qty_kg = max(Decimal("0.00"), listing.reserved_qty_kg - order.qty_kg)
            listing.save(update_fields=["reserved_qty_kg", "updated_at"])

        order.status = new_status
        order.save(update_fields=["status", "updated_at"])
        log_status_change(
            actor=actor,
            entity_type="manure_order",
            entity_id=order.id,
            readable_ref=order.readable_id,
            old_state=old_status,
            new_state=new_status,
            result=AuditResult.SUCCESS,
        )
        recipient = order.farmer_buyer if is_seller else order.manure_listing.farm_owner
        notify(
            recipient,
            "manure_order_status",
            {"ref": order.readable_id, "status": str(dict(OrderStatus.choices).get(new_status, new_status))},
        )
        return order
