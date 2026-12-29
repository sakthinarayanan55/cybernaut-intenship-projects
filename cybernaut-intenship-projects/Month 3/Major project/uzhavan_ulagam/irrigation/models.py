"""Irrigation models: FarmLand, IrrigationMotor, and CropCultivation (strictly Farmer-owned)."""
from decimal import Decimal

from django.conf import settings
from django.core.validators import MinValueValidator
from django.db import models
from django.db.models import Q
from django.templatetags.static import static
from django.utils.translation import gettext_lazy as _


class WaterSource(models.TextChoices):
    BOREWELL = "borewell", _("Borewell")
    OPEN_WELL = "open_well", _("Open Well")
    CANAL = "canal", _("Canal")
    RIVER = "river", _("River")
    POND = "pond", _("Farm Pond")


class MotorType(models.TextChoices):
    SUBMERSIBLE = "submersible", _("Submersible Motor")
    CENTRIFUGAL = "centrifugal", _("Centrifugal Pump")
    SOLAR = "solar", _("Solar Pump")
    MONOBLOCK = "monoblock", _("Monoblock Pump")
    DIESEL = "diesel", _("Diesel Pump")


class IrrigationMethod(models.TextChoices):
    DRIP = "drip", _("Drip Irrigation")
    SPRINKLER = "sprinkler", _("Sprinkler")
    FLOOD = "flood", _("Flood / Furrow")
    CANAL = "canal", _("Canal Flow")
    MANUAL = "manual", _("Manual Watering")


class CultivationStatus(models.TextChoices):
    GROWING = "growing", _("Growing")
    FLOWERING = "flowering", _("Flowering")
    READY = "ready", _("Ready to Harvest")
    HARVESTED = "harvested", _("Harvested")


class FarmLand(models.Model):
    """A plot of agricultural land owned by a Farmer."""

    farmer = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="farm_lands",
    )
    name = models.CharField(max_length=120)
    area_acres = models.DecimalField(
        max_digits=8,
        decimal_places=2,
        validators=[MinValueValidator(Decimal("0.01"))],
    )
    village_area = models.CharField(max_length=120)
    soil_type = models.CharField(max_length=60, blank=True, default="")
    water_source = models.CharField(
        max_length=20,
        choices=WaterSource.choices,
        default=WaterSource.BOREWELL,
    )
    notes = models.CharField(max_length=255, blank=True, default="")
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = _("Farm Land")
        verbose_name_plural = _("Farm Lands")
        ordering = ["name"]
        constraints = [
            models.CheckConstraint(condition=Q(area_acres__gt=0), name="farmland_area_positive"),
        ]

    def __str__(self) -> str:
        return f"{self.name} ({self.area_acres} ac)"


class IrrigationMotor(models.Model):
    """Water pump / motor installed on a Farmer's land with live ON/OFF status."""

    farmer = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="irrigation_motors",
    )
    land = models.ForeignKey(
        FarmLand,
        on_delete=models.CASCADE,
        related_name="motors",
    )
    name = models.CharField(max_length=120)
    motor_type = models.CharField(
        max_length=30,
        choices=MotorType.choices,
        default=MotorType.SUBMERSIBLE,
    )
    hp_rating = models.DecimalField(
        max_digits=6,
        decimal_places=2,
        default=Decimal("5.00"),
        validators=[MinValueValidator(Decimal("0.25"))],
    )
    is_running = models.BooleanField(default=False, db_index=True)
    last_started_at = models.DateTimeField(null=True, blank=True)
    last_stopped_at = models.DateTimeField(null=True, blank=True)
    uploaded_photo = models.TextField(blank=True, default="")
    notes = models.CharField(max_length=255, blank=True, default="")
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = _("Irrigation Motor")
        verbose_name_plural = _("Irrigation Motors")
        ordering = ["-is_running", "name"]
        constraints = [
            models.CheckConstraint(condition=Q(hp_rating__gt=0), name="motor_hp_positive"),
        ]

    @property
    def photo_url(self) -> str:
        if self.uploaded_photo:
            return self.uploaded_photo
        if self.motor_type == MotorType.SOLAR:
            return static("images/irrigation/solar-pump.jpg")
        if self.motor_type == MotorType.CENTRIFUGAL:
            return static("images/irrigation/motor-pump.jpg")
        return static("images/irrigation/motor-pump.jpg")

    def __str__(self) -> str:
        state = "ON" if self.is_running else "OFF"
        return f"{self.name} ({self.hp_rating} HP) - {state}"


class CropCultivation(models.Model):
    """Current crop cultivated on a Farmer's land plot."""

    farmer = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="cultivations",
    )
    land = models.ForeignKey(
        FarmLand,
        on_delete=models.CASCADE,
        related_name="cultivations",
    )
    crop_name = models.CharField(max_length=100)
    area_acres = models.DecimalField(
        max_digits=8,
        decimal_places=2,
        validators=[MinValueValidator(Decimal("0.01"))],
    )
    irrigation_method = models.CharField(
        max_length=20,
        choices=IrrigationMethod.choices,
        default=IrrigationMethod.DRIP,
    )
    planted_date = models.DateField(null=True, blank=True)
    expected_harvest_date = models.DateField(null=True, blank=True)
    status = models.CharField(
        max_length=20,
        choices=CultivationStatus.choices,
        default=CultivationStatus.GROWING,
        db_index=True,
    )
    notes = models.CharField(max_length=255, blank=True, default="")
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = _("Crop Cultivation")
        verbose_name_plural = _("Crop Cultivations")
        ordering = ["-created_at"]
        constraints = [
            models.CheckConstraint(condition=Q(area_acres__gt=0), name="cultivation_area_positive"),
        ]

    def __str__(self) -> str:
        return f"{self.crop_name} ({self.area_acres} ac on {self.land.name})"
