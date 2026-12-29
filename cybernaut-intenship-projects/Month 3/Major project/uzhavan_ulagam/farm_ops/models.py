"""Farm Operations models: FarmUnit, LivestockBatch, FarmEquipment (strictly private per Animal Farm Owner)."""
from decimal import Decimal

from django.conf import settings
from django.core.validators import MinValueValidator
from django.db import models
from django.db.models import Q
from django.templatetags.static import static
from django.utils.translation import gettext_lazy as _


class UnitType(models.TextChoices):
    SHED = "shed", _("Shed / House")
    COOP = "coop", _("Poultry Coop")
    PEN = "pen", _("Raised Pen")
    POND = "pond", _("Pond / Tank")
    BARN = "barn", _("Dairy Barn")
    FREE_RANGE = "free_range", _("Free-Range Yard")


class EquipmentType(models.TextChoices):
    AUTO_FEEDER = "auto_feeder", _("Auto Food Distributor")
    AUTO_DRINKER = "auto_drinker", _("Auto Water Drinker")
    AERATOR = "aerator", _("Pond Aerator")
    MILKING_MACHINE = "milking_machine", _("Milking Machine")
    COOLING_FAN = "cooling_fan", _("Cooling Fan / Fogger")
    INCUBATOR = "incubator", _("Egg Incubator")
    CHAFF_CUTTER = "chaff_cutter", _("Chaff Cutter")
    WATER_PUMP = "water_pump", _("Water Pump")


class HealthStatus(models.TextChoices):
    HEALTHY = "healthy", _("Healthy")
    UNDER_CARE = "under_care", _("Under Care")
    READY = "ready", _("Ready for Sale")


# Per-farm-type dashboard labels, carousel slides, and recommended presets
FARM_OPS_CONFIG = {
    "poultry": {
        "title": _("My Chicken Farm Management"),
        "subtitle": _("Track your sheds, hens & chicks count, auto food distributors, water drinkers, and live ON/OFF equipment status."),
        "unit_label": _("Total Sheds"),
        "stock_label": _("Total Hens / Birds"),
        "equip_label": _("Auto Feeders & Equip"),
        "unit_noun": _("Shed"),
        "stock_noun": _("Birds / Hens"),
        "stock_examples": ["Laying Hens", "Broiler Chickens", "Country Chicks"],
        "default_unit_type": UnitType.COOP,
        "equip_choices": [
            EquipmentType.AUTO_FEEDER,
            EquipmentType.AUTO_DRINKER,
            EquipmentType.COOLING_FAN,
            EquipmentType.INCUBATOR,
            EquipmentType.WATER_PUMP,
        ],
        "slides": [
            ("images/farm_ops/poultry-feeder.jpg", _("Auto Food Distributors"), _("Automated poultry feeders keep hens fed evenly with less wastage.")),
            ("images/products/live-chicken.jpg", _("Live Chicken & Hens"), _("Monitor total bird counts, shed capacity, and health status.")),
            ("images/products/eggs.jpg", _("Fresh Egg Collection"), _("Track laying hen batches and daily feed consumption.")),
        ],
    },
    "goat": {
        "title": _("My Goat Farm Management"),
        "subtitle": _("Track your raised pens, goat herd counts, auto feeders, chaff cutters, and live ON/OFF equipment status."),
        "unit_label": _("Total Pens / Sheds"),
        "stock_label": _("Total Goats"),
        "equip_label": _("Feeders & Equipment"),
        "unit_noun": _("Pen / Shed"),
        "stock_noun": _("Goats"),
        "stock_examples": ["Adult Does", "Breeding Bucks", "Goat Kids"],
        "default_unit_type": UnitType.PEN,
        "equip_choices": [
            EquipmentType.AUTO_FEEDER,
            EquipmentType.AUTO_DRINKER,
            EquipmentType.CHAFF_CUTTER,
            EquipmentType.WATER_PUMP,
            EquipmentType.COOLING_FAN,
        ],
        "slides": [
            ("images/farm_ops/goat-shed.jpg", _("Raised Goat Sheds"), _("Clean slatted-floor goat pens with feeding troughs and airflow.")),
            ("images/products/live-goat.jpg", _("Live Goat Herd"), _("Track every goat batch count, kids, and health status.")),
            ("images/products/goat-manure.jpg", _("Zero-Waste Manure"), _("Turn daily shed waste into high-value organic goat manure.")),
        ],
    },
    "fish": {
        "title": _("My Fish Farm Management"),
        "subtitle": _("Track your ponds, fish stock counts, paddlewheel aerators, auto fish feeders, and live ON/OFF status."),
        "unit_label": _("Total Ponds / Tanks"),
        "stock_label": _("Total Fish Stock"),
        "equip_label": _("Aerators & Feeders"),
        "unit_noun": _("Pond / Tank"),
        "stock_noun": _("Fish"),
        "stock_examples": ["Tilapia", "Rohu", "Catla", "Fingerlings"],
        "default_unit_type": UnitType.POND,
        "equip_choices": [
            EquipmentType.AERATOR,
            EquipmentType.AUTO_FEEDER,
            EquipmentType.WATER_PUMP,
            EquipmentType.AUTO_DRINKER,
        ],
        "slides": [
            ("images/farm_ops/fish-aerator.jpg", _("Pond Aerators"), _("Keep oxygen levels optimal and toggle aerators ON/OFF anytime.")),
            ("images/products/live-fish.jpg", _("Live Fish Ponds"), _("Track fish counts, pond capacity, and daily feed requirement.")),
            ("images/products/fish-meat.jpg", _("Fresh Pond Harvest"), _("Monitor stock batches ready for harvest and direct sale.")),
        ],
    },
    "cattle": {
        "title": _("My Cow Farm Management"),
        "subtitle": _("Track your dairy barns, cow & calf counts, milking machines, auto feeders, chaff cutters, and live ON/OFF status."),
        "unit_label": _("Total Barns / Sheds"),
        "stock_label": _("Total Cows & Calves"),
        "equip_label": _("Milking & Feed Equip"),
        "unit_noun": _("Barn / Shed"),
        "stock_noun": _("Cows"),
        "stock_examples": ["Milking Cows", "Heifers", "Calves"],
        "default_unit_type": UnitType.BARN,
        "equip_choices": [
            EquipmentType.MILKING_MACHINE,
            EquipmentType.AUTO_FEEDER,
            EquipmentType.CHAFF_CUTTER,
            EquipmentType.COOLING_FAN,
            EquipmentType.AUTO_DRINKER,
            EquipmentType.WATER_PUMP,
        ],
        "slides": [
            ("images/farm_ops/dairy-milking.jpg", _("Dairy Barn & Milking"), _("Clean cow stalls equipped with stainless steel milking machines.")),
            ("images/irrigation/motor-pump.jpg", _("Water & Cooling Systems"), _("Manage barn pumps, foggers, and daily water supply.")),
            ("images/manure.jpg", _("Cow Manure & Vermicompost"), _("Convert dairy farm waste into rich organic manure for farmers.")),
        ],
    },
    "duck": {
        "title": _("My Duck Farm Management"),
        "subtitle": _("Track your duck ponds & sheds, duck flock counts, auto feeders, egg incubators, and live ON/OFF status."),
        "unit_label": _("Total Ponds / Sheds"),
        "stock_label": _("Total Ducks"),
        "equip_label": _("Feeders & Equipment"),
        "unit_noun": _("Pond / Shed"),
        "stock_noun": _("Ducks"),
        "stock_examples": ["Laying Ducks", "Khaki Campbell", "Ducklings"],
        "default_unit_type": UnitType.POND,
        "equip_choices": [
            EquipmentType.AUTO_FEEDER,
            EquipmentType.AUTO_DRINKER,
            EquipmentType.INCUBATOR,
            EquipmentType.WATER_PUMP,
            EquipmentType.AERATOR,
        ],
        "slides": [
            ("images/products/live-duck.jpg", _("Live Duck Flock"), _("Monitor healthy white and Khaki Campbell ducks by the pond.")),
            ("images/products/duck-eggs.jpg", _("Duck Egg Production"), _("Track laying flock counts and daily feed intake.")),
            ("images/products/duck-meat.jpg", _("Fresh Duck Harvest"), _("Manage batches ready for direct farm-to-buyer sale.")),
        ],
    },
}

DEFAULT_FARM_OPS_CONFIG = FARM_OPS_CONFIG["poultry"]

# Per-farm-type equipment photo mapping (NEVER show chicken feeder on fish/duck/goat/cow farms!)
FARM_EQUIPMENT_PHOTO_MAP = {
    "poultry": {
        EquipmentType.AUTO_FEEDER: "images/farm_ops/poultry-feeder.jpg",
        EquipmentType.AUTO_DRINKER: "images/farm_ops/poultry-feeder.jpg",
        EquipmentType.COOLING_FAN: "images/farm_ops/poultry-feeder.jpg",
        EquipmentType.INCUBATOR: "images/products/eggs.jpg",
        EquipmentType.WATER_PUMP: "images/irrigation/motor-pump.jpg",
    },
    "goat": {
        EquipmentType.AUTO_FEEDER: "images/farm_ops/goat-shed.jpg",
        EquipmentType.AUTO_DRINKER: "images/farm_ops/goat-shed.jpg",
        EquipmentType.CHAFF_CUTTER: "images/farm_ops/goat-shed.jpg",
        EquipmentType.COOLING_FAN: "images/farm_ops/goat-shed.jpg",
        EquipmentType.WATER_PUMP: "images/irrigation/motor-pump.jpg",
    },
    "fish": {
        EquipmentType.AERATOR: "images/farm_ops/fish-aerator.jpg",
        EquipmentType.AUTO_FEEDER: "images/farm_ops/fish-aerator.jpg",
        EquipmentType.AUTO_DRINKER: "images/farm_ops/fish-aerator.jpg",
        EquipmentType.WATER_PUMP: "images/irrigation/motor-pump.jpg",
    },
    "cattle": {
        EquipmentType.MILKING_MACHINE: "images/farm_ops/dairy-milking.jpg",
        EquipmentType.AUTO_FEEDER: "images/farm_ops/dairy-milking.jpg",
        EquipmentType.CHAFF_CUTTER: "images/farm_ops/dairy-milking.jpg",
        EquipmentType.COOLING_FAN: "images/farm_ops/dairy-milking.jpg",
        EquipmentType.AUTO_DRINKER: "images/farm_ops/dairy-milking.jpg",
        EquipmentType.WATER_PUMP: "images/irrigation/motor-pump.jpg",
    },
    "duck": {
        EquipmentType.AUTO_FEEDER: "images/products/live-duck.jpg",
        EquipmentType.AUTO_DRINKER: "images/products/live-duck.jpg",
        EquipmentType.INCUBATOR: "images/products/duck-eggs.jpg",
        EquipmentType.AERATOR: "images/farm_ops/fish-aerator.jpg",
        EquipmentType.WATER_PUMP: "images/irrigation/motor-pump.jpg",
    },
}

EQUIPMENT_FALLBACK_PHOTO = {
    EquipmentType.AUTO_FEEDER: "images/farm_ops/poultry-feeder.jpg",
    EquipmentType.AUTO_DRINKER: "images/farm_ops/poultry-feeder.jpg",
    EquipmentType.AERATOR: "images/farm_ops/fish-aerator.jpg",
    EquipmentType.MILKING_MACHINE: "images/farm_ops/dairy-milking.jpg",
    EquipmentType.COOLING_FAN: "images/farm_ops/dairy-milking.jpg",
    EquipmentType.INCUBATOR: "images/products/eggs.jpg",
    EquipmentType.CHAFF_CUTTER: "images/farm_ops/goat-shed.jpg",
    EquipmentType.WATER_PUMP: "images/irrigation/motor-pump.jpg",
}


class FarmUnit(models.Model):
    """A shed, coop, raised pen, pond, or dairy barn belonging to one Animal Farm Owner."""

    owner = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="farm_units",
    )
    farm_type = models.CharField(max_length=20, db_index=True)
    name = models.CharField(max_length=120)
    unit_type = models.CharField(max_length=20, choices=UnitType.choices, default=UnitType.SHED)
    capacity = models.PositiveIntegerField(validators=[MinValueValidator(1)])
    area_sqft = models.DecimalField(
        max_digits=9,
        decimal_places=2,
        default=Decimal("500.00"),
        validators=[MinValueValidator(Decimal("1.00"))],
    )
    village_area = models.CharField(max_length=120, blank=True, default="")
    notes = models.CharField(max_length=255, blank=True, default="")
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = _("Farm Unit / Shed")
        verbose_name_plural = _("Farm Units / Sheds")
        ordering = ["name"]
        constraints = [
            models.CheckConstraint(condition=Q(capacity__gt=0), name="farmunit_capacity_positive"),
            models.CheckConstraint(condition=Q(area_sqft__gt=0), name="farmunit_area_positive"),
        ]

    def __str__(self) -> str:
        return f"{self.name} ({self.get_unit_type_display()})"


class LivestockBatch(models.Model):
    """Count of animals / birds / fish kept inside a FarmUnit."""

    owner = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="livestock_batches",
    )
    unit = models.ForeignKey(
        FarmUnit,
        on_delete=models.CASCADE,
        related_name="batches",
    )
    batch_name = models.CharField(max_length=100)
    count = models.PositiveIntegerField(default=0)
    daily_feed_kg = models.DecimalField(
        max_digits=8,
        decimal_places=2,
        default=Decimal("0.00"),
        validators=[MinValueValidator(Decimal("0.00"))],
    )
    health_status = models.CharField(
        max_length=20,
        choices=HealthStatus.choices,
        default=HealthStatus.HEALTHY,
        db_index=True,
    )
    notes = models.CharField(max_length=255, blank=True, default="")
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = _("Livestock Batch")
        verbose_name_plural = _("Livestock Batches")
        ordering = ["-created_at"]
        constraints = [
            models.CheckConstraint(condition=Q(daily_feed_kg__gte=0), name="batch_feed_non_neg"),
        ]

    def __str__(self) -> str:
        return f"{self.batch_name}: {self.count} ({self.unit.name})"


class FarmEquipment(models.Model):
    """Auto food distributors, drinkers, aerators, milking machines with ON/OFF state & photos."""

    owner = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="farm_equipment",
    )
    unit = models.ForeignKey(
        FarmUnit,
        on_delete=models.CASCADE,
        related_name="equipment",
    )
    name = models.CharField(max_length=120)
    equipment_type = models.CharField(
        max_length=30,
        choices=EquipmentType.choices,
        default=EquipmentType.AUTO_FEEDER,
    )
    quantity = models.PositiveIntegerField(default=1, validators=[MinValueValidator(1)])
    capacity_label = models.CharField(max_length=60, blank=True, default="")
    is_running = models.BooleanField(default=False, db_index=True)
    last_started_at = models.DateTimeField(null=True, blank=True)
    last_stopped_at = models.DateTimeField(null=True, blank=True)
    uploaded_photo = models.TextField(blank=True, default="")
    notes = models.CharField(max_length=255, blank=True, default="")
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = _("Farm Equipment")
        verbose_name_plural = _("Farm Equipment")
        ordering = ["-is_running", "name"]
        constraints = [
            models.CheckConstraint(condition=Q(quantity__gt=0), name="equipment_qty_positive"),
        ]

    @property
    def photo_url(self) -> str:
        if self.uploaded_photo:
            return self.uploaded_photo
        ftype = getattr(self.unit, "farm_type", "") or getattr(getattr(self.owner, "profile", None), "farm_animal_type", "")
        type_map = FARM_EQUIPMENT_PHOTO_MAP.get(ftype, {})
        path = type_map.get(self.equipment_type) or EQUIPMENT_FALLBACK_PHOTO.get(self.equipment_type, "images/irrigation/motor-pump.jpg")
        return static(path)

    def __str__(self) -> str:
        return f"{self.name} x{self.quantity} ({'ON' if self.is_running else 'OFF'})"
