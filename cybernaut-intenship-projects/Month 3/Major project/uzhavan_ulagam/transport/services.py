"""Unified transport services: assign Trip, sync statuses, record GPS/simulation pings, strict privacy."""
from decimal import Decimal

from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.utils import timezone
from django.utils.translation import gettext as _

from core.models import AuditResult, Role
from core.permissions import get_user_role
from core.services import log_status_change, notify
from market.models import Listing, Order, OrderStatus
from transport.models import LocationPing, PingSource, Trip, TripServiceType, TripStatus, Vehicle
from waste.models import FarmRequest, FarmRequestStatus, ManureListing, ManureOrder, WasteLot, WasteStatus

ALLOWED_TRIP_TRANSITIONS = {
    TripStatus.ASSIGNED: {TripStatus.PICKED_UP},
    TripStatus.PICKED_UP: {TripStatus.IN_TRANSIT},
    TripStatus.IN_TRANSIT: {TripStatus.DELIVERED},
    TripStatus.DELIVERED: set(),
}


def trip_parties(trip: Trip) -> tuple:
    """Return (sender_user, receiver_user) for any Trip service type."""
    if trip.service_type == TripServiceType.VEG_ORDER and trip.order:
        return trip.order.listing.farmer, trip.order.buyer
    if trip.service_type == TripServiceType.WASTE_REQUEST and trip.farm_request:
        return trip.farm_request.waste_lot.sorted_by, trip.farm_request.farm_owner
    if trip.service_type == TripServiceType.MANURE_ORDER and trip.manure_order:
        return trip.manure_order.manure_listing.farm_owner, trip.manure_order.farmer_buyer
    return None, None


def can_view_trip(user, trip: Trip) -> bool:
    """Strict privacy: only assigned transporter, sender, receiver, Waste Manager (for waste), or Admin."""
    if not user or not user.is_authenticated:
        return False
    role = get_user_role(user)
    if role == Role.ADMIN:
        return True
    if user.id == trip.transporter_id:
        return True
    if trip.service_type == TripServiceType.WASTE_REQUEST and role == Role.WASTE_MANAGER:
        return True
    sender, receiver = trip_parties(trip)
    if sender and user.id == sender.id:
        return True
    if receiver and user.id == receiver.id:
        return True
    return False


def assign_trip(*, actor, service_type: str, target_id: int, vehicle_id: int) -> Trip:
    """Create a unified Trip for an accepted Veg Order, approved Farm Request, or accepted Manure Order."""
    role = get_user_role(actor)
    vehicle = Vehicle.objects.select_related("transporter", "transporter__profile").get(pk=vehicle_id, is_active=True)

    with transaction.atomic():
        kwargs = {
            "service_type": service_type,
            "transporter": vehicle.transporter,
            "vehicle": vehicle,
            "status": TripStatus.ASSIGNED,
        }
        notify_users = [vehicle.transporter]

        if service_type == TripServiceType.VEG_ORDER:
            order = Order.objects.select_for_update().select_related("listing", "listing__farmer", "buyer").get(pk=target_id)
            if actor.id != order.listing.farmer_id and role != Role.ADMIN:
                raise PermissionDenied(_("Only the listing farmer can assign transport for this order."))
            if order.status != OrderStatus.ACCEPTED:
                raise ValidationError(_("Order must be Accepted before assigning transport."))
            if hasattr(order, "trip"):
                return order.trip
            kwargs.update(
                order=order,
                pickup_area=order.listing.village_area,
                pickup_lat=order.listing.pickup_lat,
                pickup_lng=order.listing.pickup_lng,
                drop_area=order.drop_area,
                drop_lat=order.drop_lat,
                drop_lng=order.drop_lng,
            )
            notify_users.append(order.buyer)

        elif service_type == TripServiceType.WASTE_REQUEST:
            fr = FarmRequest.objects.select_for_update().select_related("waste_lot", "farm_owner").get(pk=target_id)
            if role not in (Role.WASTE_MANAGER, Role.ADMIN):
                raise PermissionDenied(_("Only Wastage Managers can assign transport for feed requests."))
            if fr.status != FarmRequestStatus.APPROVED:
                raise ValidationError(_("Feed request must be Approved before assigning transport."))
            if hasattr(fr, "trip"):
                return fr.trip
            kwargs.update(
                farm_request=fr,
                pickup_area=fr.waste_lot.village_area,
                pickup_lat=fr.waste_lot.pickup_lat,
                pickup_lng=fr.waste_lot.pickup_lng,
                drop_area=fr.drop_area,
                drop_lat=fr.drop_lat,
                drop_lng=fr.drop_lng,
            )
            notify_users.append(fr.farm_owner)

        elif service_type == TripServiceType.MANURE_ORDER:
            mo = ManureOrder.objects.select_for_update().select_related("manure_listing", "manure_listing__farm_owner", "farmer_buyer").get(pk=target_id)
            if actor.id != mo.manure_listing.farm_owner_id and role != Role.ADMIN:
                raise PermissionDenied(_("Only the farm owner can assign transport for this manure order."))
            if mo.status != OrderStatus.ACCEPTED:
                raise ValidationError(_("Manure order must be Accepted before assigning transport."))
            if hasattr(mo, "trip"):
                return mo.trip
            kwargs.update(
                manure_order=mo,
                pickup_area=mo.manure_listing.village_area,
                pickup_lat=mo.manure_listing.pickup_lat,
                pickup_lng=mo.manure_listing.pickup_lng,
                drop_area=mo.drop_area,
                drop_lat=mo.drop_lat,
                drop_lng=mo.drop_lng,
            )
            notify_users.append(mo.farmer_buyer)
        else:
            raise ValidationError(_("Invalid trip service type."))

        trip = Trip.objects.create(**kwargs)
        # Seed initial vehicle position ping at pickup
        LocationPing.objects.create(
            trip=trip,
            lat=trip.pickup_lat,
            lng=trip.pickup_lng,
            source=PingSource.GPS,
        )
        log_status_change(
            actor=actor,
            entity_type="trip",
            entity_id=trip.id,
            readable_ref=trip.readable_id,
            old_state="",
            new_state=TripStatus.ASSIGNED,
            result=AuditResult.SUCCESS,
            note=f"{service_type} assigned to {vehicle.vehicle_number}",
        )
        for u in notify_users:
            notify(u, "trip_assigned", {"ref": trip.readable_id})
        return trip


def update_trip_status(*, trip_id: int, actor, new_status: str) -> Trip:
    """Transporter (or Admin) updates trip status and automatically syncs the linked order/request."""
    role = get_user_role(actor)

    with transaction.atomic():
        trip = Trip.objects.select_for_update().select_related("order", "farm_request", "manure_order").get(pk=trip_id)
        if actor.id != trip.transporter_id and role != Role.ADMIN:
            raise PermissionDenied(_("Only the assigned transporter can update this trip."))

        old_status = trip.status
        if new_status not in ALLOWED_TRIP_TRANSITIONS.get(old_status, set()):
            raise ValidationError(_("This trip status change is not allowed."))

        now = timezone.now()
        trip.status = new_status
        if new_status == TripStatus.PICKED_UP:
            trip.picked_up_at = now
        elif new_status == TripStatus.DELIVERED:
            trip.delivered_at = now
        trip.save(update_fields=["status", "picked_up_at", "delivered_at", "updated_at"])

        # Sync linked record inside the same atomic transaction
        if trip.order_id:
            order = Order.objects.select_for_update().get(pk=trip.order_id)
            if new_status == TripStatus.PICKED_UP:
                order.status = OrderStatus.PICKED_UP
            elif new_status == TripStatus.IN_TRANSIT:
                order.status = OrderStatus.IN_TRANSIT
            elif new_status == TripStatus.DELIVERED:
                order.status = OrderStatus.DELIVERED
                listing = Listing.objects.select_for_update().get(pk=order.listing_id)
                listing.reserved_qty_kg = max(Decimal("0.00"), listing.reserved_qty_kg - order.qty_kg)
                listing.save(update_fields=["reserved_qty_kg", "updated_at"])
            order.save(update_fields=["status", "updated_at"])

        elif trip.farm_request_id:
            fr = FarmRequest.objects.select_for_update().get(pk=trip.farm_request_id)
            lot = WasteLot.objects.select_for_update().get(pk=fr.waste_lot_id)
            if new_status == TripStatus.IN_TRANSIT:
                fr.status = FarmRequestStatus.IN_TRANSIT
                lot.status = WasteStatus.IN_TRANSIT
                lot.save(update_fields=["status", "updated_at"])
                fr.save(update_fields=["status", "updated_at"])
            elif new_status == TripStatus.DELIVERED:
                fr.status = FarmRequestStatus.RECEIVED
                lot.reserved_qty_kg = max(Decimal("0.00"), lot.reserved_qty_kg - fr.qty_kg)
                lot.status = WasteStatus.RECEIVED
                lot.save(update_fields=["reserved_qty_kg", "status", "updated_at"])
                fr.save(update_fields=["status", "updated_at"])

        elif trip.manure_order_id:
            mo = ManureOrder.objects.select_for_update().get(pk=trip.manure_order_id)
            if new_status == TripStatus.PICKED_UP:
                mo.status = OrderStatus.PICKED_UP
            elif new_status == TripStatus.IN_TRANSIT:
                mo.status = OrderStatus.IN_TRANSIT
            elif new_status == TripStatus.DELIVERED:
                mo.status = OrderStatus.DELIVERED
                ml = ManureListing.objects.select_for_update().get(pk=mo.manure_listing_id)
                ml.reserved_qty_kg = max(Decimal("0.00"), ml.reserved_qty_kg - mo.qty_kg)
                ml.save(update_fields=["reserved_qty_kg", "updated_at"])
            mo.save(update_fields=["status", "updated_at"])

        log_status_change(
            actor=actor,
            entity_type="trip",
            entity_id=trip.id,
            readable_ref=trip.readable_id,
            old_state=old_status,
            new_state=new_status,
            result=AuditResult.SUCCESS,
        )
        sender, receiver = trip_parties(trip)
        status_label = str(dict(TripStatus.choices).get(new_status, new_status))
        for u in filter(None, [sender, receiver]):
            notify(u, "trip_status", {"ref": trip.readable_id, "status": status_label})
        return trip


def record_location_ping(*, trip_id: int, actor, lat: Decimal, lng: Decimal, source: str = PingSource.GPS) -> LocationPing:
    """Save a live GPS or demo-simulation coordinate ping and update transporter's live base coords."""
    role = get_user_role(actor)
    trip = Trip.objects.select_related("transporter__profile").get(pk=trip_id)
    if actor.id != trip.transporter_id and role != Role.ADMIN:
        raise PermissionDenied(_("Only the assigned transporter can send location pings."))
    if source not in (PingSource.GPS, PingSource.SIMULATION):
        source = PingSource.GPS
    if not (Decimal("-90") <= lat <= Decimal("90") and Decimal("-180") <= lng <= Decimal("180")):
        raise ValidationError(_("Invalid map coordinates."))

    ping = LocationPing.objects.create(trip=trip, lat=lat, lng=lng, source=source)
    if hasattr(trip.transporter, "profile"):
        trip.transporter.profile.base_lat = lat
        trip.transporter.profile.base_lng = lng
        trip.transporter.profile.save(update_fields=["base_lat", "base_lng", "updated_at"])
    return ping
