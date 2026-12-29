"""Market models: Listing and Order with strict DB stock & price constraints."""
from decimal import Decimal

from django.conf import settings
from django.core.validators import MinValueValidator
from django.db import models
from django.db.models import F, Q
from django.utils import timezone
from django.utils.translation import gettext_lazy as _

from core.models import Vegetable, generate_readable_id


class QualityGrade(models.TextChoices):
    A = "A", _("Grade A")
    B = "B", _("Grade B")
    C = "C", _("Grade C")


class ListingStatus(models.TextChoices):
    LISTED = "listed", _("Listed")
    SOLD_OUT = "sold_out", _("Sold out")
    EXPIRED = "expired", _("Expired")


class Listing(models.Model):
    """Vegetable listing created by a Farmer with farmer-defined price per kg."""

    readable_id = models.CharField(max_length=20, unique=True, blank=True, db_index=True)
    farmer = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="listings",
    )
    vegetable = models.ForeignKey(
        Vegetable,
        on_delete=models.PROTECT,
        related_name="listings",
    )
    grade = models.CharField(max_length=1, choices=QualityGrade.choices, db_index=True)
    price_per_kg = models.DecimalField(
        max_digits=8,
        decimal_places=2,
        validators=[MinValueValidator(Decimal("0.01"))],
        help_text=_("Farmer sets own price per kg. System never sets prices."),
    )
    initial_qty_kg = models.DecimalField(
        max_digits=10,
        decimal_places=2,
        validators=[MinValueValidator(Decimal("0.01"))],
    )
    available_qty_kg = models.DecimalField(
        max_digits=10,
        decimal_places=2,
        validators=[MinValueValidator(Decimal("0.00"))],
    )
    reserved_qty_kg = models.DecimalField(
        max_digits=10,
        decimal_places=2,
        default=Decimal("0.00"),
        validators=[MinValueValidator(Decimal("0.00"))],
    )
    village_area = models.CharField(max_length=120, db_index=True)
    pickup_lat = models.DecimalField(max_digits=9, decimal_places=6, default=Decimal("11.016844"))
    pickup_lng = models.DecimalField(max_digits=9, decimal_places=6, default=Decimal("76.955832"))
    uploaded_photo = models.TextField(
        blank=True,
        default="",
        help_text=_("Optional farmer-uploaded photo stored safely as data URI (no server disk writes)."),
    )
    notes = models.CharField(max_length=255, blank=True)
    expires_at = models.DateTimeField(db_index=True)
    waste_moved = models.BooleanField(default=False, db_index=True)
    status = models.CharField(
        max_length=20,
        choices=ListingStatus.choices,
        default=ListingStatus.LISTED,
        db_index=True,
    )
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = _("Listing")
        verbose_name_plural = _("Listings")
        ordering = ["-created_at"]
        indexes = [
            models.Index(fields=["status", "expires_at"], name="listing_status_expires_idx"),
            models.Index(fields=["farmer", "status"], name="listing_farmer_status_idx"),
        ]
        constraints = [
            models.CheckConstraint(condition=Q(price_per_kg__gt=0), name="listing_price_positive"),
            models.CheckConstraint(condition=Q(initial_qty_kg__gt=0), name="listing_initial_qty_positive"),
            models.CheckConstraint(condition=Q(available_qty_kg__gte=0), name="listing_available_non_neg"),
            models.CheckConstraint(condition=Q(reserved_qty_kg__gte=0), name="listing_reserved_non_neg"),
            models.CheckConstraint(
                condition=Q(available_qty_kg__lte=F("initial_qty_kg") - F("reserved_qty_kg")),
                name="listing_stock_within_initial",
            ),
        ]

    def save(self, *args, **kwargs):
        if not self.expires_at and self.vegetable_id:
            from datetime import timedelta

            self.expires_at = timezone.now() + timedelta(hours=self.vegetable.shelf_life_hours)
        if self.pk is None and not self.readable_id:
            super().save(*args, **kwargs)
            self.readable_id = generate_readable_id("LST", self.pk)
            Listing.objects.filter(pk=self.pk).update(readable_id=self.readable_id)
            return
        super().save(*args, **kwargs)

    @property
    def is_expired(self) -> bool:
        return timezone.now() >= self.expires_at

    @property
    def photo_url(self) -> str:
        """Return farmer's uploaded photo if present, else realistic vegetable studio photo."""
        if self.uploaded_photo:
            return self.uploaded_photo
        from django.templatetags.static import static

        return static(self.vegetable.image_path)

    def __str__(self) -> str:
        return f"{self.readable_id} - {self.vegetable.name_en} ({self.grade}) {self.available_qty_kg} kg"


class OrderStatus(models.TextChoices):
    ORDERED = "ordered", _("Ordered")
    PAID = "paid", _("Paid")
    ACCEPTED = "accepted", _("Accepted")
    PICKED_UP = "picked_up", _("Picked up")
    IN_TRANSIT = "in_transit", _("In transit")
    DELIVERED = "delivered", _("Delivered")
    REJECTED = "rejected", _("Rejected")
    CANCELLED = "cancelled", _("Cancelled")
    REFUNDED = "refunded", _("Refunded")


class PaymentState(models.TextChoices):
    UNPAID = "unpaid", _("Unpaid")
    PENDING = "pending", _("Payment Pending")
    PAID = "paid", _("Paid")
    FAILED = "failed", _("Payment Failed")
    REFUNDED = "refunded", _("Refunded")


class Order(models.Model):
    """Buyer order referencing a specific farmer Listing."""

    readable_id = models.CharField(max_length=20, unique=True, blank=True, db_index=True)
    listing = models.ForeignKey(Listing, on_delete=models.PROTECT, related_name="orders")
    buyer = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="veg_orders",
    )
    qty_kg = models.DecimalField(
        max_digits=10,
        decimal_places=2,
        validators=[MinValueValidator(Decimal("0.01"))],
    )
    unit_price = models.DecimalField(
        max_digits=8,
        decimal_places=2,
        validators=[MinValueValidator(Decimal("0.01"))],
    )
    total_price = models.DecimalField(
        max_digits=12,
        decimal_places=2,
        validators=[MinValueValidator(Decimal("0.01"))],
    )
    drop_area = models.CharField(max_length=120)
    drop_lat = models.DecimalField(max_digits=9, decimal_places=6, default=Decimal("11.004556"))
    drop_lng = models.DecimalField(max_digits=9, decimal_places=6, default=Decimal("76.961632"))
    status = models.CharField(
        max_length=20,
        choices=OrderStatus.choices,
        default=OrderStatus.ORDERED,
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
    note = models.CharField(max_length=255, blank=True)
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = _("Order")
        verbose_name_plural = _("Orders")
        ordering = ["-created_at"]
        indexes = [
            models.Index(fields=["status", "created_at"], name="order_status_created_idx"),
            models.Index(fields=["buyer", "status"], name="order_buyer_status_idx"),
            models.Index(fields=["payment_status", "created_at"], name="order_paystatus_created_idx"),
        ]
        constraints = [
            models.CheckConstraint(condition=Q(qty_kg__gt=0), name="order_qty_positive"),
            models.CheckConstraint(condition=Q(unit_price__gt=0), name="order_unit_price_positive"),
            models.CheckConstraint(condition=Q(total_price__gt=0), name="order_total_price_positive"),
        ]

    def save(self, *args, **kwargs):
        if self.pk is None and not self.readable_id:
            super().save(*args, **kwargs)
            self.readable_id = generate_readable_id("ORD", self.pk)
            Order.objects.filter(pk=self.pk).update(readable_id=self.readable_id)
            return
        super().save(*args, **kwargs)

    def __str__(self) -> str:
        return f"{self.readable_id} - {self.qty_kg} kg ({self.get_status_display()})"
