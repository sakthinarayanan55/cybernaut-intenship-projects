"""Transport models: Vehicle, unified Trip (veg/waste/manure), and LocationPing."""
from decimal import Decimal

from django.conf import settings
from django.core.validators import MinValueValidator
from django.db import models
from django.db.models import Q
from django.utils.translation import gettext_lazy as _

from core.models import generate_readable_id
from market.models import Order, PaymentState
from waste.models import FarmRequest, ManureOrder


class VehicleType(models.TextChoices):
    MINI_TRUCK = "mini_truck", _("Mini Truck")
    TRUCK = "truck", _("Heavy Truck")
    PICKUP_VAN = "pickup_van", _("Pickup Van")
    TRACTOR = "tractor", _("Tractor")
    TRACTOR_TRAILER = "tractor_trailer", _("Tractor Trailer")
    TRAILER = "trailer", _("Trailer")
    HARVESTER = "harvester", _("Harvester")
    THREE_WHEELER = "three_wheeler", _("Goods Auto")


class Vehicle(models.Model):
    """Demo vehicle assigned to a Transporter / Vehicle Owner."""

    transporter = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="vehicles",
    )
    name = models.CharField(
        max_length=80,
        blank=True,
        default="",
        help_text=_("Optional vehicle title, e.g. Mahindra Bolero Pickup."),
    )
    vehicle_number = models.CharField(max_length=30, unique=True)
    vehicle_type = models.CharField(max_length=20, choices=VehicleType.choices, db_index=True)
    capacity_kg = models.DecimalField(
        max_digits=10,
        decimal_places=2,
        validators=[MinValueValidator(Decimal("1.00"))],
    )
    rent_per_10km = models.DecimalField(
        max_digits=8,
        decimal_places=2,
        default=Decimal("0.00"),
        validators=[MinValueValidator(Decimal("0.00"))],
        help_text=_("Transport rent rate for 10 km (₹)."),
    )
    base_fare = models.DecimalField(
        max_digits=8,
        decimal_places=2,
        default=Decimal("150.00"),
        validators=[MinValueValidator(Decimal("0.00"))],
        help_text=_("Minimum base booking charge (₹)."),
    )
    location = models.CharField(
        max_length=120,
        blank=True,
        default="",
        db_index=True,
        help_text=_("Base village/hub location of this vehicle."),
    )
    description = models.CharField(max_length=255, blank=True, default="")
    uploaded_photo = models.TextField(blank=True, default="")
    is_available = models.BooleanField(default=True, db_index=True)
    is_active = models.BooleanField(default=True, db_index=True)
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        verbose_name = _("Vehicle")
        verbose_name_plural = _("Vehicles")
        ordering = ["vehicle_number"]
        indexes = [
            models.Index(fields=["is_active", "is_available"], name="vehicle_active_avail_idx"),
            models.Index(fields=["vehicle_type", "is_available"], name="vehicle_type_avail_idx"),
            models.Index(fields=["transporter", "is_available"], name="vehicle_owner_avail_idx"),
        ]
        constraints = [
            models.CheckConstraint(condition=Q(capacity_kg__gt=0), name="vehicle_capacity_positive"),
            models.CheckConstraint(condition=Q(rent_per_10km__gte=0), name="vehicle_rent_non_negative"),
        ]

    @property
    def display_name(self) -> str:
        return self.name.strip() or f"{self.get_vehicle_type_display()} ({self.vehicle_number})"

    @property
    def effective_location(self) -> str:
        if self.location:
            return self.location
        prof = getattr(self.transporter, "profile", None)
        return prof.village_area if prof and prof.village_area else "-"

    @property
    def photo_url(self) -> str:
        if self.uploaded_photo:
            return self.uploaded_photo
        from django.templatetags.static import static

        if self.vehicle_type in (VehicleType.TRACTOR, VehicleType.TRACTOR_TRAILER, VehicleType.HARVESTER, VehicleType.TRAILER):
            return static("images/transport-tractor.jpg")
        if self.vehicle_type in (VehicleType.PICKUP_VAN, VehicleType.THREE_WHEELER):
            return static("images/transport-van.jpg")
        return static("images/transport-fleet.jpg")

    def __str__(self) -> str:
        return f"{self.vehicle_number} ({self.get_vehicle_type_display()}, {self.capacity_kg} kg)"


class VehicleBookingStatus(models.TextChoices):
    PENDING = "pending", _("Pending Payment")
    PAID = "paid", _("Paid")
    CONFIRMED = "confirmed", _("Confirmed")
    IN_PROGRESS = "in_progress", _("In Progress")
    COMPLETED = "completed", _("Completed")
    CANCELLED = "cancelled", _("Cancelled")
    REFUNDED = "refunded", _("Refunded")


class VehicleBooking(models.Model):
    """Direct booking of a transport/agricultural vehicle by any user."""

    readable_id = models.CharField(max_length=20, unique=True, blank=True, db_index=True)
    vehicle = models.ForeignKey(Vehicle, on_delete=models.PROTECT, related_name="bookings")
    renter = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="vehicle_bookings",
    )
    owner = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="incoming_vehicle_bookings",
    )
    pickup_location = models.CharField(max_length=160)
    drop_location = models.CharField(max_length=160)
    distance_km = models.DecimalField(
        max_digits=8,
        decimal_places=2,
        default=Decimal("10.00"),
        validators=[MinValueValidator(Decimal("1.00"))],
    )
    booking_date = models.DateField()
    duration_days = models.PositiveIntegerField(default=1, validators=[MinValueValidator(1)])
    cargo_description = models.CharField(max_length=200, blank=True, default="")
    unit_rate = models.DecimalField(
        max_digits=10,
        decimal_places=2,
        validators=[MinValueValidator(Decimal("0.00"))],
        help_text=_("Server-captured rate per 10 km."),
    )
    total_price = models.DecimalField(
        max_digits=12,
        decimal_places=2,
        validators=[MinValueValidator(Decimal("0.01"))],
        help_text=_("Server-computed fare (before GST)."),
    )
    status = models.CharField(
        max_length=20,
        choices=VehicleBookingStatus.choices,
        default=VehicleBookingStatus.PENDING,
        db_index=True,
    )
    payment_status = models.CharField(
        max_length=20,
        choices=PaymentState.choices,
        default=PaymentState.UNPAID,
        db_index=True,
    )
    is_paid = models.BooleanField(default=False, db_index=True)
    paid_at = models.DateTimeField(null=True, blank=True)
    idempotency_key = models.CharField(max_length=64, unique=True)
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = _("Vehicle Booking")
        verbose_name_plural = _("Vehicle Bookings")
        ordering = ["-created_at"]
        indexes = [
            models.Index(fields=["status", "created_at"], name="vbook_status_created_idx"),
            models.Index(fields=["renter", "status"], name="vbook_renter_status_idx"),
            models.Index(fields=["owner", "status"], name="vbook_owner_status_idx"),
        ]

    def save(self, *args, **kwargs):
        if self.pk is None and not self.readable_id:
            super().save(*args, **kwargs)
            self.readable_id = generate_readable_id("VBK", self.pk)
            VehicleBooking.objects.filter(pk=self.pk).update(readable_id=self.readable_id)
            return
        super().save(*args, **kwargs)

    def __str__(self) -> str:
        return f"{self.readable_id} - {self.vehicle.vehicle_number} ({self.get_status_display()})"


class TripServiceType(models.TextChoices):
    VEG_ORDER = "veg_order", _("Vegetable Delivery")
    WASTE_REQUEST = "waste_request", _("Wastage Feed Delivery")
    MANURE_ORDER = "manure_order", _("Manure Delivery")


class TripStatus(models.TextChoices):
    ASSIGNED = "assigned", _("Assigned")
    PICKED_UP = "picked_up", _("Picked up")
    IN_TRANSIT = "in_transit", _("In transit")
    DELIVERED = "delivered", _("Delivered")


class Trip(models.Model):
    """Single unified Trip model shared across vegetable, waste, and manure deliveries."""

    readable_id = models.CharField(max_length=20, unique=True, blank=True, db_index=True)
    service_type = models.CharField(max_length=20, choices=TripServiceType.choices, db_index=True)
    # Exactly one of these three foreign keys must be populated (enforced by DB constraint)
    order = models.OneToOneField(
        Order,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="trip",
    )
    farm_request = models.OneToOneField(
        FarmRequest,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="trip",
    )
    manure_order = models.OneToOneField(
        ManureOrder,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="trip",
    )
    transporter = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="trips",
    )
    vehicle = models.ForeignKey(
        Vehicle,
        on_delete=models.PROTECT,
        related_name="trips",
    )
    pickup_area = models.CharField(max_length=120)
    pickup_lat = models.DecimalField(max_digits=9, decimal_places=6)
    pickup_lng = models.DecimalField(max_digits=9, decimal_places=6)
    drop_area = models.CharField(max_length=120)
    drop_lat = models.DecimalField(max_digits=9, decimal_places=6)
    drop_lng = models.DecimalField(max_digits=9, decimal_places=6)
    status = models.CharField(
        max_length=20,
        choices=TripStatus.choices,
        default=TripStatus.ASSIGNED,
        db_index=True,
    )
    assigned_at = models.DateTimeField(auto_now_add=True)
    picked_up_at = models.DateTimeField(null=True, blank=True)
    delivered_at = models.DateTimeField(null=True, blank=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = _("Trip")
        verbose_name_plural = _("Trips")
        ordering = ["-assigned_at"]
        constraints = [
            models.CheckConstraint(
                condition=(
                    (Q(order__isnull=False) & Q(farm_request__isnull=True) & Q(manure_order__isnull=True))
                    | (Q(order__isnull=True) & Q(farm_request__isnull=False) & Q(manure_order__isnull=True))
                    | (Q(order__isnull=True) & Q(farm_request__isnull=True) & Q(manure_order__isnull=False))
                ),
                name="trip_exactly_one_target",
            ),
        ]

    def save(self, *args, **kwargs):
        if self.pk is None and not self.readable_id:
            super().save(*args, **kwargs)
            self.readable_id = generate_readable_id("TRP", self.pk)
            Trip.objects.filter(pk=self.pk).update(readable_id=self.readable_id)
            return
        super().save(*args, **kwargs)

    @property
    def target_object(self):
        return self.order or self.farm_request or self.manure_order

    def __str__(self) -> str:
        return f"{self.readable_id} ({self.get_service_type_display()}) - {self.get_status_display()}"


class PingSource(models.TextChoices):
    GPS = "gps", _("Live GPS")
    SIMULATION = "simulation", _("Demo simulation")


class LocationPing(models.Model):
    """Timestamped coordinate ping along a Trip route."""

    trip = models.ForeignKey(Trip, on_delete=models.CASCADE, related_name="pings")
    lat = models.DecimalField(max_digits=9, decimal_places=6)
    lng = models.DecimalField(max_digits=9, decimal_places=6)
    source = models.CharField(max_length=15, choices=PingSource.choices, default=PingSource.GPS)
    recorded_at = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        verbose_name = _("Location Ping")
        verbose_name_plural = _("Location Pings")
        ordering = ["recorded_at"]

    def __str__(self) -> str:
        return f"{self.trip.readable_id}: ({self.lat}, {self.lng}) [{self.source}]"
