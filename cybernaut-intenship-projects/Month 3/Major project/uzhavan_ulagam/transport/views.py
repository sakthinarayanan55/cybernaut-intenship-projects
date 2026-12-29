"""Transport views: Vehicle Owners Directory, Available Vehicles with filters/booking, trips & tracking."""
import json
import uuid
from decimal import Decimal, InvalidOperation

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.contrib.auth.models import User
from django.contrib.contenttypes.models import ContentType
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.paginator import Paginator
from django.db import transaction
from django.db.models import Count, Prefetch, Q
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils.translation import gettext as _
from django.views.decorators.http import require_GET, require_POST

from core.models import AuditResult, Role
from core.permissions import get_user_role, role_required
from core.services import log_status_change, notify
from transport.forms import VehicleBookingForm, VehicleForm
from transport.models import (
    PingSource,
    Trip,
    TripServiceType,
    TripStatus,
    Vehicle,
    VehicleBooking,
    VehicleBookingStatus,
    VehicleType,
)
from transport.services import assign_trip, can_view_trip, record_location_ping, trip_parties, update_trip_status


def compute_vehicle_fare(vehicle: Vehicle, distance_km: Decimal, duration_days: int) -> Decimal:
    """Server-side fare computation — never trust client amounts."""
    base = Decimal(vehicle.base_fare or 0)
    rate_per_10km = Decimal(vehicle.rent_per_10km or 0)
    distance_charge = (Decimal(distance_km) / Decimal("10.00")) * rate_per_10km
    single_day_fare = max(base, distance_charge)
    total = (single_day_fare * Decimal(max(1, duration_days))).quantize(Decimal("0.01"))
    return max(Decimal("1.00"), total)


def transport_directory_view(request):
    """
    Upgraded Transport page:
    - Directory of vehicle owners (name, contact, rating, location, active count)
    - Available vehicles grid with type, capacity, location, availability, price filters + search + sort + pagination
    """
    q = request.GET.get("q", "").strip()
    vtype = request.GET.get("type", "").strip()
    location = request.GET.get("location", "").strip()
    min_cap = request.GET.get("min_cap", "").strip()
    max_price = request.GET.get("max_price", "").strip()
    availability = request.GET.get("availability", "available").strip().lower()
    sort_by = request.GET.get("sort", "newest").strip()

    # Prefetch only active vehicles cleanly (no N+1 query inside loop)
    active_vehicles_qs = Vehicle.objects.filter(is_active=True).defer("uploaded_photo")
    transporters = (
        User.objects.filter(profile__role=Role.TRANSPORTER)
        .select_related("profile")
        .prefetch_related(Prefetch("vehicles", queryset=active_vehicles_qs, to_attr="active_vehicles"))
        .annotate(
            total_vehicles=Count("vehicles", filter=Q(vehicles__is_active=True)),
            avail_vehicles=Count("vehicles", filter=Q(vehicles__is_active=True, vehicles__is_available=True)),
        )
        .order_by("first_name", "username")
    )

    vehicles_qs = Vehicle.objects.filter(is_active=True).select_related("transporter", "transporter__profile")
    if availability == "available":
        vehicles_qs = vehicles_qs.filter(is_available=True)
    elif availability == "busy":
        vehicles_qs = vehicles_qs.filter(is_available=False)
    # availability == "all" shows both available and busy vehicles

    if vtype and vtype in dict(VehicleType.choices):
        vehicles_qs = vehicles_qs.filter(vehicle_type=vtype)
    if location:
        vehicles_qs = vehicles_qs.filter(
            Q(location__icontains=location) | Q(transporter__profile__village_area__icontains=location)
        )
    if q:
        vehicles_qs = vehicles_qs.filter(
            Q(name__icontains=q)
            | Q(vehicle_number__icontains=q)
            | Q(location__icontains=q)
            | Q(transporter__first_name__icontains=q)
            | Q(transporter__username__icontains=q)
            | Q(transporter__profile__village_area__icontains=location or q)
        )
    if min_cap:
        try:
            mc = Decimal(min_cap)
            if mc > 0:
                vehicles_qs = vehicles_qs.filter(capacity_kg__gte=mc)
        except InvalidOperation:
            pass
    if max_price:
        try:
            mp = Decimal(max_price)
            if mp >= 0:
                vehicles_qs = vehicles_qs.filter(rent_per_10km__lte=mp)
        except InvalidOperation:
            pass

    if sort_by == "price_asc":
        vehicles_qs = vehicles_qs.order_by("rent_per_10km", "vehicle_number")
    elif sort_by == "price_desc":
        vehicles_qs = vehicles_qs.order_by("-rent_per_10km", "vehicle_number")
    elif sort_by == "capacity_desc":
        vehicles_qs = vehicles_qs.order_by("-capacity_kg", "vehicle_number")
    else:
        vehicles_qs = vehicles_qs.order_by("-is_available", "-created_at")

    page_obj = Paginator(vehicles_qs, 12).get_page(request.GET.get("page"))

    map_points = []
    for t in transporters:
        prof = t.profile
        map_points.append(
            {
                "name": prof.display_name,
                "phone": prof.contact_phone or "-",
                "area": prof.village_area or "-",
                "lat": float(prof.base_lat),
                "lng": float(prof.base_lng),
                "vehicles": [
                    {
                        "number": v.vehicle_number,
                        "type": str(v.get_vehicle_type_display()),
                        "capacity": str(v.capacity_kg),
                    }
                    for v in getattr(t, "active_vehicles", [])
                ],
            }
        )

    return render(
        request,
        "transport/directory.html",
        {
            "section": "transport",
            "transporters": transporters,
            "vehicles": page_obj.object_list,
            "page_obj": page_obj,
            "vehicle_types": VehicleType.choices,
            "filters": {
                "q": q,
                "type": vtype,
                "location": location,
                "min_cap": min_cap,
                "max_price": max_price,
                "availability": availability,
                "sort": sort_by,
            },
            "map_points_json": json.dumps(map_points),
        },
    )


@login_required
def book_vehicle_view(request, pk: int):
    """Direct vehicle booking flow -> creates pending VehicleBooking -> redirects to payment checkout."""
    vehicle = get_object_or_404(
        Vehicle.objects.select_related("transporter", "transporter__profile"),
        pk=pk,
        is_active=True,
    )
    if request.user.id == vehicle.transporter_id:
        messages.error(request, _("You cannot book your own vehicle."))
        return redirect("transport:directory")
    if not vehicle.is_available:
        messages.warning(request, _("This vehicle is currently unavailable for booking."))
        return redirect("transport:directory")

    default_area = request.user.profile.village_area if hasattr(request.user, "profile") else ""
    if request.method == "POST":
        form = VehicleBookingForm(request.POST)
        if form.is_valid():
            idem_key = form.cleaned_data["idempotency_key"]
            existing = VehicleBooking.objects.filter(idempotency_key=idem_key).first()
            if existing:
                return redirect("payments:checkout", tx_type="transport_booking", object_id=existing.pk)

            distance = form.cleaned_data["distance_km"]
            days = form.cleaned_data["duration_days"]
            total_fare = compute_vehicle_fare(vehicle, distance, days)

            with transaction.atomic():
                booking = VehicleBooking.objects.create(
                    vehicle=vehicle,
                    renter=request.user,
                    owner=vehicle.transporter,
                    pickup_location=form.cleaned_data["pickup_location"],
                    drop_location=form.cleaned_data["drop_location"],
                    distance_km=distance,
                    booking_date=form.cleaned_data["booking_date"],
                    duration_days=days,
                    cargo_description=form.cleaned_data["cargo_description"],
                    unit_rate=vehicle.rent_per_10km,
                    total_price=total_fare,
                    status=VehicleBookingStatus.PENDING,
                    idempotency_key=idem_key,
                )
                log_status_change(
                    actor=request.user,
                    entity_type="vehicle_booking",
                    entity_id=booking.id,
                    readable_ref=booking.readable_id,
                    old_state="",
                    new_state=VehicleBookingStatus.PENDING,
                    result=AuditResult.SUCCESS,
                    note=f"Booked {vehicle.vehicle_number} ({distance} km, {days}d)",
                )
                notify(vehicle.transporter, "order_placed", {"ref": booking.readable_id, "qty": f"{distance} km"})
            messages.success(
                request,
                _("Vehicle booking %(ref)s created! Complete payment to confirm and generate your invoice.")
                % {"ref": booking.readable_id},
            )
            return redirect("payments:checkout", tx_type="transport_booking", object_id=booking.pk)
    else:
        form = VehicleBookingForm(
            initial={
                "pickup_location": vehicle.effective_location,
                "drop_location": default_area,
                "idempotency_key": f"vbk-{uuid.uuid4().hex}",
            }
        )

    return render(
        request,
        "transport/book_vehicle.html",
        {
            "section": "transport",
            "vehicle": vehicle,
            "form": form,
        },
    )


@login_required
def bookings_list_view(request):
    """Paginated list of direct vehicle bookings (renter, vehicle owner, or admin)."""
    from payments.models import Invoice

    role = get_user_role(request.user)
    if role == Role.ADMIN:
        qs = VehicleBooking.objects.all()
    else:
        qs = VehicleBooking.objects.filter(Q(renter=request.user) | Q(owner=request.user))

    qs = qs.select_related("vehicle", "renter__profile", "owner__profile").order_by("-created_at")
    page_obj = Paginator(qs, 12).get_page(request.GET.get("page"))

    ct = ContentType.objects.get_for_model(VehicleBooking)
    ids = [b.pk for b in page_obj.object_list]
    inv_map = {inv.object_id: inv for inv in Invoice.objects.filter(content_type=ct, object_id__in=ids)} if ids else {}
    for b in page_obj.object_list:
        b.invoice_obj = inv_map.get(b.pk)

    return render(
        request,
        "transport/bookings_list.html",
        {
            "section": "transport",
            "bookings": page_obj.object_list,
            "page_obj": page_obj,
        },
    )


@role_required(Role.TRANSPORTER)
@require_POST
def toggle_vehicle_availability_view(request, pk: int):
    vehicle = get_object_or_404(Vehicle, pk=pk)
    role = get_user_role(request.user)
    if vehicle.transporter_id != request.user.id and role != Role.ADMIN:
        raise PermissionDenied(_("Not allowed."))
    vehicle.is_available = not vehicle.is_available
    vehicle.save(update_fields=["is_available"])
    messages.success(
        request,
        _("%(num)s marked as %(state)s.")
        % {"num": vehicle.vehicle_number, "state": _("Available") if vehicle.is_available else _("Unavailable")},
    )
    return redirect("transport:my_trips")


@login_required
def my_trips_view(request):
    """Show trips the logged-in user participates in (+ vehicle management for Transporters)."""
    role = get_user_role(request.user)
    if role == Role.ADMIN:
        trips = Trip.objects.all()
    elif role == Role.TRANSPORTER:
        trips = Trip.objects.filter(transporter=request.user)
    elif role == Role.WASTE_MANAGER:
        trips = Trip.objects.filter(service_type=TripServiceType.WASTE_REQUEST)
    else:
        from django.db.models import Q

        trips = Trip.objects.filter(
            Q(order__buyer=request.user)
            | Q(order__listing__farmer=request.user)
            | Q(farm_request__farm_owner=request.user)
            | Q(manure_order__farmer_buyer=request.user)
            | Q(manure_order__manure_listing__farm_owner=request.user)
        ).distinct()

    trips = trips.select_related("transporter__profile", "vehicle", "order", "farm_request", "manure_order")
    vehicles = Vehicle.objects.filter(transporter=request.user) if role in (Role.TRANSPORTER, Role.ADMIN) else []

    if request.method == "POST" and role in (Role.TRANSPORTER, Role.ADMIN):
        num = request.POST.get("vehicle_number", "").strip().upper()
        vtype_raw = request.POST.get("vehicle_type", VehicleType.MINI_TRUCK).strip()
        vtype = next(
            (k for k, lbl in VehicleType.choices if vtype_raw.lower() in (k.lower(), str(lbl).lower())),
            vtype_raw[:20] or VehicleType.MINI_TRUCK,
        )
        cap_raw = request.POST.get("capacity_kg", "500")
        rent_raw = request.POST.get("rent_per_10km", "0").strip() or "0"
        try:
            cap = Decimal(cap_raw)
            rent = Decimal(rent_raw)
            if not num or cap <= 0 or rent < 0:
                raise ValidationError(_("Enter a valid vehicle number, positive capacity, and non-negative rent for 10 km."))
            Vehicle.objects.create(
                transporter=request.user,
                vehicle_number=num,
                vehicle_type=vtype,
                capacity_kg=cap,
                rent_per_10km=rent,
            )
            messages.success(request, _("Vehicle added!"))
            return redirect("transport:my_trips")
        except (ValidationError, InvalidOperation) as exc:
            msg = exc.messages[0] if hasattr(exc, "messages") else str(exc)
            messages.error(request, msg)
        except Exception as exc:
            messages.error(request, str(exc))

    return render(
        request,
        "transport/my_trips.html",
        {
            "section": "transport",
            "trips": trips,
            "vehicles": vehicles,
            "vehicle_types": VehicleType.choices,
            "is_transporter": role in (Role.TRANSPORTER, Role.ADMIN),
        },
    )


@role_required(Role.TRANSPORTER)
def add_vehicle_view(request):
    """Dedicated Add Vehicle page with rent for 10 km (₹)."""
    if request.method == "POST":
        num = request.POST.get("vehicle_number", "").strip().upper()
        vtype_raw = request.POST.get("vehicle_type", VehicleType.MINI_TRUCK).strip()
        vtype = next(
            (k for k, lbl in VehicleType.choices if vtype_raw.lower() in (k.lower(), str(lbl).lower())),
            vtype_raw[:20] or VehicleType.MINI_TRUCK,
        )
        cap_raw = request.POST.get("capacity_kg", "").strip()
        rent_raw = request.POST.get("rent_per_10km", "").strip()
        try:
            cap = Decimal(cap_raw)
            rent = Decimal(rent_raw)
            if not num or cap <= 0 or rent < 0:
                raise ValidationError(_("Enter a valid vehicle number, positive capacity, and non-negative rent for 10 km."))
            Vehicle.objects.create(
                transporter=request.user,
                vehicle_number=num,
                vehicle_type=vtype,
                capacity_kg=cap,
                rent_per_10km=rent,
            )
            messages.success(request, _("Vehicle added!"))
            return redirect("transport:directory")
        except (ValidationError, InvalidOperation) as exc:
            msg = exc.messages[0] if hasattr(exc, "messages") else str(exc)
            messages.error(request, msg)
        except Exception as exc:
            messages.error(request, str(exc))

    return render(
        request,
        "transport/add_vehicle.html",
        {
            "section": "transport",
            "vehicle_types": VehicleType.choices,
        },
    )


@login_required
def assign_trip_view(request, service_type: str, target_id: int):
    """Choose a transporter & vehicle to dispatch an accepted Order / approved Feed Request / accepted Manure Order."""
    vehicles = Vehicle.objects.filter(is_active=True).select_related("transporter__profile")
    if request.method == "POST":
        vehicle_id = request.POST.get("vehicle_id", "")
        try:
            trip = assign_trip(
                actor=request.user,
                service_type=service_type,
                target_id=target_id,
                vehicle_id=int(vehicle_id),
            )
            messages.success(request, _("Trip %(ref)s assigned!") % {"ref": trip.readable_id})
            return redirect("transport:trip_detail", pk=trip.pk)
        except (ValidationError, PermissionDenied, ValueError) as exc:
            messages.error(request, exc.messages[0] if hasattr(exc, "messages") else str(exc))

    return render(
        request,
        "transport/assign_trip.html",
        {
            "section": "transport",
            "service_type": service_type,
            "target_id": target_id,
            "vehicles": vehicles,
        },
    )


@login_required
def trip_detail_view(request, pk: int):
    """Private trip tracking page with Leaflet map, contact numbers, GPS push & Simulate trip demo."""
    trip = get_object_or_404(
        Trip.objects.select_related(
            "transporter__profile",
            "vehicle",
            "order__listing__farmer__profile",
            "order__buyer__profile",
            "farm_request__farm_owner__profile",
            "manure_order__manure_listing__farm_owner__profile",
            "manure_order__farmer_buyer__profile",
        ),
        pk=pk,
    )
    if not can_view_trip(request.user, trip):
        log_status_change(
            actor=request.user,
            entity_type="trip",
            entity_id=trip.id,
            readable_ref=trip.readable_id,
            result=AuditResult.DENIED,
            note="Unauthorized trip privacy check",
        )
        raise PermissionDenied(_("You do not have permission to view this trip."))

    role = get_user_role(request.user)
    is_driver = request.user.id == trip.transporter_id or role == Role.ADMIN
    sender, receiver = trip_parties(trip)
    latest_ping = trip.pings.order_by("-recorded_at").first()

    map_config = {
        "tripId": trip.pk,
        "pickup": [float(trip.pickup_lat), float(trip.pickup_lng)],
        "drop": [float(trip.drop_lat), float(trip.drop_lng)],
        "pickupArea": trip.pickup_area,
        "dropArea": trip.drop_area,
        "current": [
            float(latest_ping.lat if latest_ping else trip.pickup_lat),
            float(latest_ping.lng if latest_ping else trip.pickup_lng),
        ],
        "status": trip.status,
        "isDriver": is_driver,
    }
    return render(
        request,
        "transport/trip_detail.html",
        {
            "section": "transport",
            "trip": trip,
            "sender": sender,
            "receiver": receiver,
            "is_driver": is_driver,
            "map_config_json": json.dumps(map_config),
        },
    )


@login_required
@require_POST
def trip_status_action_view(request, pk: int):
    new_status = request.POST.get("status", "").strip()
    try:
        trip = update_trip_status(trip_id=pk, actor=request.user, new_status=new_status)
        messages.success(
            request,
            _("Trip %(ref)s updated to %(status)s.") % {"ref": trip.readable_id, "status": trip.get_status_display()},
        )
    except (ValidationError, PermissionDenied) as exc:
        messages.error(request, exc.messages[0] if hasattr(exc, "messages") else str(exc))
    return redirect("transport:trip_detail", pk=pk)


@login_required
@require_POST
def trip_ping_api(request, pk: int):
    """Receive live GPS or demo-simulation coordinates."""
    try:
        payload = json.loads(request.body.decode("utf-8"))
        lat = Decimal(str(payload.get("lat")))
        lng = Decimal(str(payload.get("lng")))
        source = str(payload.get("source", PingSource.GPS))
        ping = record_location_ping(trip_id=pk, actor=request.user, lat=lat, lng=lng, source=source)
        return JsonResponse({"ok": True, "lat": float(ping.lat), "lng": float(ping.lng), "source": ping.source})
    except PermissionDenied as exc:
        return JsonResponse({"error": str(exc)}, status=403)
    except (ValidationError, InvalidOperation, ValueError, json.JSONDecodeError) as exc:
        return JsonResponse({"error": str(exc)}, status=400)


@login_required
@require_GET
def trip_state_api(request, pk: int):
    """Polling endpoint returning latest marker location & status for a private Trip."""
    trip = get_object_or_404(Trip, pk=pk)
    if not can_view_trip(request.user, trip):
        return JsonResponse({"error": "Forbidden"}, status=403)
    latest = trip.pings.order_by("-recorded_at").first()
    return JsonResponse(
        {
            "ok": True,
            "status": trip.status,
            "status_display": str(trip.get_status_display()),
            "lat": float(latest.lat if latest else trip.pickup_lat),
            "lng": float(latest.lng if latest else trip.pickup_lng),
        }
    )
