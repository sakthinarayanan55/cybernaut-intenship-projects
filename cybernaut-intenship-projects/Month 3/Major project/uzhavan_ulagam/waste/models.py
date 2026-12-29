"""Waste & Animal Farm models: WasteLot, FarmRequest, ManureListing, ManureOrder."""
from decimal import Decimal

from django.conf import settings
from django.core.validators import MinValueValidator
from django.db import models
from django.db.models import F, Q
from django.utils.translation import gettext_lazy as _

from core.models import Vegetable, generate_readable_id
from market.models import Listing, OrderStatus, PaymentState


class WasteDisposition(models.TextChoices):
    UNSORTED = "unsorted", _("Unsorted")
    FEED_SAFE = "feed_safe", _("Feed-safe")
    COMPOST_ONLY = "compost_only", _("Compost only")


class WasteStatus(models.TextChoices):
    IN_STORE = "in_store", _("In store")
    SORTED = "sorted", _("Sorted")
    REQUESTED = "requested", _("Requested")
    APPROVED = "approved", _("Approved")
    IN_TRANSIT = "in_transit", _("In transit")
    RECEIVED = "received", _("Received")
    COMPOSTED = "composted", _("Composted")


class WasteLot(models.Model):
    """Unsold expired vegetable stock automatically moved into the Waste Store."""

    readable_id = models.CharField(max_length=20, unique=True, blank=True, db_index=True)
    listing = models.ForeignKey(
        Listing,
        on_delete=models.PROTECT,
        related_name="waste_lots",
    )
    source = models.CharField(
        max_length=20,
        default="expiry",
        help_text=_("Origin: 'expiry' (auto-expired) or 'late_cancel' (cancelled after expiry)."),
    )
    vegetable = models.ForeignKey(Vegetable, on_delete=models.PROTECT, related_name="waste_lots")
    qty_kg = models.DecimalField(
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
    grade_from_listing = models.CharField(max_length=1)
    disposition = models.CharField(
        max_length=20,
        choices=WasteDisposition.choices,
        default=WasteDisposition.UNSORTED,
        db_index=True,
    )
    suitable_animals = models.CharField(
        max_length=60,
        blank=True,
        help_text=_("Comma-separated animal types: poultry,goat,cattle,duck"),
    )
    village_area = models.CharField(max_length=120)
    pickup_lat = models.DecimalField(max_digits=9, decimal_places=6, default=Decimal("11.016844"))
    pickup_lng = models.DecimalField(max_digits=9, decimal_places=6, default=Decimal("76.955832"))
    notes = models.CharField(max_length=255, blank=True)
    status = models.CharField(
        max_length=20,
        choices=WasteStatus.choices,
        default=WasteStatus.IN_STORE,
        db_index=True,
    )
    sorted_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="sorted_waste_lots",
    )
    sorted_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = _("Wastage Lot")
        verbose_name_plural = _("Wastage Lots")
        ordering = ["-created_at"]
        constraints = [
            models.CheckConstraint(condition=Q(qty_kg__gt=0), name="waste_qty_positive"),
            models.CheckConstraint(condition=Q(available_qty_kg__gte=0), name="waste_avail_non_neg"),
            models.CheckConstraint(condition=Q(reserved_qty_kg__gte=0), name="waste_reserved_non_neg"),
            models.CheckConstraint(
                condition=Q(available_qty_kg__lte=F("qty_kg") - F("reserved_qty_kg")),
                name="waste_stock_within_total",
            ),
            # Guarantees idempotent auto-expiry: at most one 'expiry' WasteLot per Listing
            models.UniqueConstraint(
                fields=["listing"],
                condition=Q(source="expiry"),
                name="unique_expiry_waste_per_listing",
            ),
        ]

    def save(self, *args, **kwargs):
        if self.pk is None and not self.readable_id:
            super().save(*args, **kwargs)
            self.readable_id = generate_readable_id("WST", self.pk)
            WasteLot.objects.filter(pk=self.pk).update(readable_id=self.readable_id)
            return
        super().save(*args, **kwargs)

    def suitable_animals_list(self) -> list[str]:
        return [a.strip() for a in self.suitable_animals.split(",") if a.strip()]

    def suitable_animals_display(self) -> str:
        label_map = {
            "poultry": _("Poultry"),
            "goat": _("Goat"),
            "cattle": _("Cattle"),
            "duck": _("Duck"),
            "fish": _("Fish"),
        }
        return ", ".join(str(label_map.get(a, a)) for a in self.suitable_animals_list())

    def __str__(self) -> str:
        return f"{self.readable_id} - {self.vegetable.name_en} ({self.available_qty_kg} kg)"


class FarmRequestStatus(models.TextChoices):
    REQUESTED = "requested", _("Requested")
    APPROVED = "approved", _("Approved")
    IN_TRANSIT = "in_transit", _("In transit")
    RECEIVED = "received", _("Received")
    REJECTED = "rejected", _("Rejected")
    CANCELLED = "cancelled", _("Cancelled")


class FarmRequest(models.Model):
    """Animal Farm Owner request for a feed-safe WasteLot."""

    readable_id = models.CharField(max_length=20, unique=True, blank=True, db_index=True)
    waste_lot = models.ForeignKey(WasteLot, on_delete=models.PROTECT, related_name="farm_requests")
    farm_owner = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="farm_requests",
    )
    qty_kg = models.DecimalField(
        max_digits=10,
        decimal_places=2,
        validators=[MinValueValidator(Decimal("0.01"))],
    )
    drop_area = models.CharField(max_length=120)
    drop_lat = models.DecimalField(max_digits=9, decimal_places=6, default=Decimal("10.991234"))
    drop_lng = models.DecimalField(max_digits=9, decimal_places=6, default=Decimal("76.982345"))
    status = models.CharField(
        max_length=20,
        choices=FarmRequestStatus.choices,
        default=FarmRequestStatus.REQUESTED,
        db_index=True,
    )
    approved_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="approved_farm_requests",
    )
    idempotency_key = models.CharField(max_length=64, unique=True)
    note = models.CharField(max_length=255, blank=True)
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = _("Farm Feed Request")
        verbose_name_plural = _("Farm Feed Requests")
        ordering = ["-created_at"]
        constraints = [
            models.CheckConstraint(condition=Q(qty_kg__gt=0), name="farmreq_qty_positive"),
        ]

    def save(self, *args, **kwargs):
        if self.pk is None and not self.readable_id:
            super().save(*args, **kwargs)
            self.readable_id = generate_readable_id("FRQ", self.pk)
            FarmRequest.objects.filter(pk=self.pk).update(readable_id=self.readable_id)
            return
        super().save(*args, **kwargs)

    def __str__(self) -> str:
        return f"{self.readable_id} - {self.qty_kg} kg ({self.get_status_display()})"


class ProductCategory(models.TextChoices):
    POULTRY = "poultry", _("Chicken (Poultry) Farm")
    GOAT = "goat", _("Goat Farm")
    FISH = "fish", _("Fish Farm")
    CATTLE = "cattle", _("Cow (Cattle) Farm")
    DUCK = "duck", _("Duck Farm")
    MANURE = "manure", _("Organic Manure")


class ManureType(models.TextChoices):
    # Poultry Farm Owner products
    EGGS = "eggs", _("Eggs")
    LIVE_CHICKEN = "live_chicken", _("Live Chicken")
    CHICKEN_MEAT = "chicken_meat", _("Chicken Meat")
    POULTRY = "poultry", _("Chicken Wastage / Poultry Manure")
    # Goat Farm Owner products
    LIVE_GOAT = "live_goat", _("Live Goats")
    MUTTON_MEAT = "mutton_meat", _("Mutton Meat")
    GOAT = "goat", _("Goat Wastage / Goat Manure")
    # Fish Farm Owner products
    FISH_MEAT = "fish_meat", _("Fish Meat")
    LIVE_FISH = "live_fish", _("Live Fish")
    # Cattle / Duck / Compost manure & Duck products
    DUCK_EGGS = "duck_eggs", _("Duck Eggs")
    LIVE_DUCK = "live_duck", _("Live Duck")
    DUCK_MEAT = "duck_meat", _("Duck Meat")
    CATTLE = "cattle", _("Cow / Cattle Manure")
    DUCK = "duck", _("Duck manure")
    VERMICOMPOST = "vermicompost", _("Vermicompost")


class ProductUnit(models.TextChoices):
    KG = "kg", _("kg")
    PIECE = "piece", _("piece")
    TRAY = "tray", _("tray (30 eggs)")
    HEAD = "head", _("head / animal")


PRODUCT_CATEGORY_MAP = {
    ManureType.EGGS: ProductCategory.POULTRY,
    ManureType.LIVE_CHICKEN: ProductCategory.POULTRY,
    ManureType.CHICKEN_MEAT: ProductCategory.POULTRY,
    ManureType.POULTRY: ProductCategory.POULTRY,
    ManureType.LIVE_GOAT: ProductCategory.GOAT,
    ManureType.MUTTON_MEAT: ProductCategory.GOAT,
    ManureType.GOAT: ProductCategory.GOAT,
    ManureType.FISH_MEAT: ProductCategory.FISH,
    ManureType.LIVE_FISH: ProductCategory.FISH,
    ManureType.DUCK_EGGS: ProductCategory.DUCK,
    ManureType.LIVE_DUCK: ProductCategory.DUCK,
    ManureType.DUCK_MEAT: ProductCategory.DUCK,
    ManureType.CATTLE: ProductCategory.CATTLE,
    ManureType.DUCK: ProductCategory.DUCK,
    ManureType.VERMICOMPOST: ProductCategory.MANURE,
}

FARM_TYPE_PRODUCTS = {
    "poultry": [
        (ManureType.EGGS, _("Eggs")),
        (ManureType.LIVE_CHICKEN, _("Live Chicken")),
        (ManureType.CHICKEN_MEAT, _("Chicken Meat")),
        (ManureType.POULTRY, _("Chicken Wastage / Manure")),
    ],
    "goat": [
        (ManureType.LIVE_GOAT, _("Live Goats")),
        (ManureType.MUTTON_MEAT, _("Mutton Meat")),
        (ManureType.GOAT, _("Goat Wastage / Manure")),
    ],
    "fish": [
        (ManureType.FISH_MEAT, _("Fish Meat")),
        (ManureType.LIVE_FISH, _("Live Fish")),
    ],
    "cattle": [
        (ManureType.CATTLE, _("Cow / Cattle Manure")),
        (ManureType.VERMICOMPOST, _("Vermicompost")),
    ],
    "duck": [
        (ManureType.DUCK_EGGS, _("Duck Eggs")),
        (ManureType.LIVE_DUCK, _("Live Duck")),
        (ManureType.DUCK_MEAT, _("Duck Meat")),
        (ManureType.DUCK, _("Duck Manure")),
    ],
}


def get_allowed_product_codes(farm_animal_type: str) -> list[str]:
    """Return canonical ManureType codes allowed for a specific farm type."""
    return [code for code, _ in FARM_TYPE_PRODUCTS.get(farm_animal_type or "", [])]


def get_foreign_product_codes(farm_animal_type: str) -> set[str]:
    """Return canonical ManureType codes belonging to OTHER farm types."""
    if not farm_animal_type or farm_animal_type not in FARM_TYPE_PRODUCTS:
        return set()
    allowed = set(get_allowed_product_codes(farm_animal_type))
    return {code for code, _ in ManureType.choices if code not in allowed}

DEFAULT_PRODUCT_UNIT = {
    ManureType.EGGS: ProductUnit.TRAY,
    ManureType.LIVE_GOAT: ProductUnit.HEAD,
    ManureType.LIVE_CHICKEN: ProductUnit.KG,
    ManureType.CHICKEN_MEAT: ProductUnit.KG,
    ManureType.MUTTON_MEAT: ProductUnit.KG,
    ManureType.FISH_MEAT: ProductUnit.KG,
    ManureType.LIVE_FISH: ProductUnit.KG,
    ManureType.DUCK_EGGS: ProductUnit.TRAY,
    ManureType.LIVE_DUCK: ProductUnit.KG,
    ManureType.DUCK_MEAT: ProductUnit.KG,
}

# Strict separation: Manure Market shows ONLY manure; Meat & Live Animals Showcase shows ONLY meat/eggs/live animals
MANURE_PRODUCT_TYPES = [
    ManureType.POULTRY,
    ManureType.GOAT,
    ManureType.CATTLE,
    ManureType.DUCK,
    ManureType.VERMICOMPOST,
]

MEAT_ANIMAL_PRODUCT_TYPES = [
    ManureType.EGGS,
    ManureType.LIVE_CHICKEN,
    ManureType.CHICKEN_MEAT,
    ManureType.LIVE_GOAT,
    ManureType.MUTTON_MEAT,
    ManureType.FISH_MEAT,
    ManureType.LIVE_FISH,
    ManureType.DUCK_EGGS,
    ManureType.LIVE_DUCK,
    ManureType.DUCK_MEAT,
]

PRODUCT_STATIC_IMAGE_MAP = {
    ManureType.EGGS: "images/products/eggs.jpg",
    ManureType.LIVE_CHICKEN: "images/products/live-chicken.jpg",
    ManureType.CHICKEN_MEAT: "images/products/chicken-meat.jpg",
    ManureType.LIVE_GOAT: "images/products/live-goat.jpg",
    ManureType.MUTTON_MEAT: "images/products/mutton-meat.jpg",
    ManureType.FISH_MEAT: "images/products/fish-meat.jpg",
    ManureType.LIVE_FISH: "images/products/live-fish.jpg",
    ManureType.DUCK_EGGS: "images/products/duck-eggs.jpg",
    ManureType.LIVE_DUCK: "images/products/live-duck.jpg",
    ManureType.DUCK_MEAT: "images/products/duck-meat.jpg",
    ManureType.POULTRY: "images/products/poultry-manure.jpg",
    ManureType.GOAT: "images/products/goat-manure.jpg",
    ManureType.CATTLE: "images/manure.jpg",
    ManureType.DUCK: "images/manure.jpg",
    ManureType.VERMICOMPOST: "images/manure.jpg",
}


class ManureListing(models.Model):
    """Farm product or natural manure listed by an Animal/Fish Farm Owner (Poultry, Goat, Fish, Cattle, Duck)."""

    readable_id = models.CharField(max_length=20, unique=True, blank=True, db_index=True)
    farm_owner = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="manure_listings",
    )
    category = models.CharField(
        max_length=20,
        choices=ProductCategory.choices,
        default=ProductCategory.MANURE,
        db_index=True,
    )
    manure_type = models.CharField(max_length=20, choices=ManureType.choices, db_index=True)
    unit = models.CharField(
        max_length=12,
        choices=ProductUnit.choices,
        default=ProductUnit.KG,
    )
    price_per_kg = models.DecimalField(
        max_digits=8,
        decimal_places=2,
        validators=[MinValueValidator(Decimal("0.01"))],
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
    pickup_lat = models.DecimalField(max_digits=9, decimal_places=6, default=Decimal("10.991234"))
    pickup_lng = models.DecimalField(max_digits=9, decimal_places=6, default=Decimal("76.982345"))
    uploaded_photo = models.TextField(
        blank=True,
        default="",
        help_text=_("Optional photo stored safely in database (no server disk writes)."),
    )
    notes = models.CharField(max_length=255, blank=True)
    is_active = models.BooleanField(default=True, db_index=True)
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = _("Manure Listing")
        verbose_name_plural = _("Manure Listings")
        ordering = ["-created_at"]
        constraints = [
            models.CheckConstraint(condition=Q(price_per_kg__gt=0), name="manure_price_positive"),
            models.CheckConstraint(condition=Q(initial_qty_kg__gt=0), name="manure_initial_positive"),
            models.CheckConstraint(condition=Q(available_qty_kg__gte=0), name="manure_avail_non_neg"),
            models.CheckConstraint(condition=Q(reserved_qty_kg__gte=0), name="manure_reserved_non_neg"),
            models.CheckConstraint(
                condition=Q(available_qty_kg__lte=F("initial_qty_kg") - F("reserved_qty_kg")),
                name="manure_stock_within_initial",
            ),
        ]

    def save(self, *args, **kwargs):
        if self.manure_type in PRODUCT_CATEGORY_MAP:
            self.category = PRODUCT_CATEGORY_MAP[self.manure_type]
        if self.pk is None and not self.readable_id:
            super().save(*args, **kwargs)
            self.readable_id = generate_readable_id("MNR", self.pk)
            ManureListing.objects.filter(pk=self.pk).update(readable_id=self.readable_id)
            return
        super().save(*args, **kwargs)

    @property
    def photo_url(self) -> str:
        if self.uploaded_photo:
            return self.uploaded_photo
        from django.templatetags.static import static

        return static(PRODUCT_STATIC_IMAGE_MAP.get(self.manure_type, "images/manure.jpg"))

    def __str__(self) -> str:
        return f"{self.readable_id} - {self.get_manure_type_display()} ({self.available_qty_kg} kg)"


class ManureOrder(models.Model):
    """Farmer order for natural manure (reuses OrderStatus lifecycle)."""

    readable_id = models.CharField(max_length=20, unique=True, blank=True, db_index=True)
    manure_listing = models.ForeignKey(
        ManureListing,
        on_delete=models.PROTECT,
        related_name="orders",
    )
    farmer_buyer = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="manure_orders",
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
    drop_lat = models.DecimalField(max_digits=9, decimal_places=6, default=Decimal("11.016844"))
    drop_lng = models.DecimalField(max_digits=9, decimal_places=6, default=Decimal("76.955832"))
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
        verbose_name = _("Manure Order")
        verbose_name_plural = _("Manure Orders")
        ordering = ["-created_at"]
        indexes = [
            models.Index(fields=["status", "created_at"], name="manure_ord_status_dt_idx"),
            models.Index(fields=["farmer_buyer", "status"], name="manure_ord_buyer_st_idx"),
            models.Index(fields=["payment_status", "created_at"], name="manure_ord_pay_dt_idx"),
        ]
        constraints = [
            models.CheckConstraint(condition=Q(qty_kg__gt=0), name="manure_order_qty_positive"),
            models.CheckConstraint(condition=Q(unit_price__gt=0), name="manure_order_unit_positive"),
            models.CheckConstraint(condition=Q(total_price__gt=0), name="manure_order_total_positive"),
        ]

    def save(self, *args, **kwargs):
        if self.pk is None and not self.readable_id:
            super().save(*args, **kwargs)
            self.readable_id = generate_readable_id("MOD", self.pk)
            ManureOrder.objects.filter(pk=self.pk).update(readable_id=self.readable_id)
            return
        super().save(*args, **kwargs)

    def __str__(self) -> str:
        return f"{self.readable_id} - {self.qty_kg} kg ({self.get_status_display()})"
