"""Core models: UserProfile, Vegetable, StatusHistory, Notification."""
from decimal import Decimal

from django.conf import settings
from django.core.validators import MinValueValidator
from django.db import models
from django.db.models import Q
from django.utils.translation import get_language, gettext_lazy as _


def generate_readable_id(prefix: str, pk: int) -> str:
    """Create human-friendly IDs like LST-0001, ORD-0042, TRP-0007."""
    return f"{prefix}-{pk:04d}"


class Role(models.TextChoices):
    FARMER = "farmer", _("Farmer")
    BUYER = "buyer", _("Buyer")
    TRANSPORTER = "transporter", _("Transporter")
    WASTE_MANAGER = "waste_manager", _("Wastage Manager")
    FARM_OWNER = "farm_owner", _("Animal Farm Owner")
    ADMIN = "admin", _("Admin")


class AnimalType(models.TextChoices):
    NONE = "", _("Not applicable")
    POULTRY = "poultry", _("Chicken (Poultry)")
    GOAT = "goat", _("Goat")
    FISH = "fish", _("Fish")
    CATTLE = "cattle", _("Cow (Cattle)")
    DUCK = "duck", _("Duck")


class VerificationStatus(models.TextChoices):
    PENDING = "pending", _("Pending Admin Approval")
    APPROVED = "approved", _("Approved / Verified")
    REJECTED = "rejected", _("Rejected")


class UserProfile(models.Model):
    """Role and non-sensitive pickup profile attached 1-to-1 to Django User."""

    user = models.OneToOneField(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="profile",
    )
    role = models.CharField(
        max_length=20,
        choices=Role.choices,
        default=Role.BUYER,
        db_index=True,
    )
    village_area = models.CharField(
        max_length=120,
        blank=True,
        help_text=_("Village or pickup point name only (no home address)."),
    )
    contact_phone = models.CharField(
        max_length=20,
        blank=True,
        default="",
        help_text=_("Demo pickup contact number only (no sensitive personal info)."),
    )
    business_name = models.CharField(
        max_length=120,
        blank=True,
        default="",
        help_text=_("Optional business/farm name shown on invoices."),
    )
    gstin = models.CharField(
        max_length=20,
        blank=True,
        default="",
        help_text=_("Optional GSTIN / tax ID (enables B2B tax fields on invoices)."),
    )
    rating = models.DecimalField(
        max_digits=3,
        decimal_places=2,
        default=Decimal("4.60"),
        help_text=_("Marketplace rating out of 5."),
    )
    base_lat = models.DecimalField(max_digits=9, decimal_places=6, default=Decimal("11.016844"))
    base_lng = models.DecimalField(max_digits=9, decimal_places=6, default=Decimal("76.955832"))
    farm_animal_type = models.CharField(
        max_length=20,
        choices=AnimalType.choices,
        blank=True,
        default="",
        help_text=_("Required only for Animal Farm Owner accounts."),
    )
    is_verified = models.BooleanField(default=False, db_index=True)
    verification_status = models.CharField(
        max_length=20,
        choices=VerificationStatus.choices,
        default=VerificationStatus.APPROVED,
        db_index=True,
    )
    verification_note = models.CharField(max_length=255, blank=True, default="")
    business_photo = models.TextField(
        blank=True,
        default="",
        help_text=_("Clean business photo (farm/goats/poultry/fish tank/vehicle) stored safely as data URI."),
    )
    preferred_lang = models.CharField(
        max_length=5,
        choices=[("en", "English"), ("ta", "தமிழ்")],
        default="en",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = _("User Profile")
        verbose_name_plural = _("User Profiles")
        ordering = ["user__username"]
        indexes = [
            models.Index(fields=["role", "is_verified"], name="profile_role_verified_idx"),
        ]

    def __str__(self) -> str:
        return f"{self.user.username} ({self.get_role_display()})"

    @property
    def display_name(self) -> str:
        from core.i18n_names import localize_text

        full = self.user.get_full_name().strip()
        raw = full if full else self.user.username
        return localize_text(raw)

    @property
    def localized_village_area(self) -> str:
        from core.i18n_names import localize_text

        return localize_text(self.village_area)

    @property
    def is_vendor(self) -> bool:
        return self.role in (Role.FARMER, Role.TRANSPORTER, Role.WASTE_MANAGER, Role.FARM_OWNER)

    @property
    def role_badge_label(self) -> str:
        """Human-friendly active role label distinguishing Poultry, Goat, Fish, Cattle farm owners."""
        if self.role == Role.FARM_OWNER and self.farm_animal_type:
            return _("%(animal)s Farm Owner") % {"animal": self.get_farm_animal_type_display()}
        return str(self.get_role_display())


class Vegetable(models.Model):
    """Master data for vegetables with bilingual names and editable shelf life."""

    code = models.SlugField(max_length=40, unique=True)
    name_en = models.CharField(max_length=80)
    name_ta = models.CharField(max_length=120)
    shelf_life_hours = models.PositiveIntegerField(
        validators=[MinValueValidator(1)],
        help_text=_("Hours from listing time before unsold stock moves to Wastage Store. Tomato = 36."),
    )
    image_path = models.CharField(
        max_length=200,
        help_text=_("Static asset path inside static/, e.g. images/vegetables/tomato.svg"),
    )
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = _("Vegetable")
        verbose_name_plural = _("Vegetables")
        ordering = ["name_en"]
        constraints = [
            models.CheckConstraint(
                condition=Q(shelf_life_hours__gt=0),
                name="veg_shelf_life_positive",
            ),
        ]

    @property
    def localized_name(self) -> str:
        lang = (get_language() or "en").split("-")[0]
        return self.name_ta if lang == "ta" else self.name_en

    def __str__(self) -> str:
        return f"{self.name_en} / {self.name_ta} ({self.shelf_life_hours}h)"


class AuditResult(models.TextChoices):
    SUCCESS = "success", _("Success")
    DENIED = "denied", _("Denied")
    FAILED = "failed", _("Failed")


class StatusHistory(models.Model):
    """Immutable audit log recording every state transition and denied access."""

    actor = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="audit_events",
    )
    entity_type = models.CharField(max_length=40, db_index=True)
    entity_id = models.PositiveIntegerField(null=True, blank=True)
    readable_ref = models.CharField(max_length=40, blank=True, db_index=True)
    old_state = models.CharField(max_length=40, blank=True)
    new_state = models.CharField(max_length=40, blank=True)
    result = models.CharField(
        max_length=15,
        choices=AuditResult.choices,
        default=AuditResult.SUCCESS,
        db_index=True,
    )
    note = models.CharField(max_length=255, blank=True)
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        verbose_name = _("Status History")
        verbose_name_plural = _("Status History Logs")
        ordering = ["-created_at"]

    def __str__(self) -> str:
        actor_name = self.actor.username if self.actor else "system"
        return f"[{self.result}] {self.entity_type} {self.readable_ref}: {self.old_state} -> {self.new_state} by {actor_name}"


class Notification(models.Model):
    """Bilingual notification storing message_key + JSON context so switching EN/TA translates past alerts."""

    recipient = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="notifications",
    )
    message_key = models.CharField(max_length=80)
    context_json = models.JSONField(default=dict, blank=True)
    is_read = models.BooleanField(default=False, db_index=True)
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        verbose_name = _("Notification")
        verbose_name_plural = _("Notifications")
        ordering = ["-created_at"]

    def __str__(self) -> str:
        return f"To {self.recipient.username}: {self.message_key}"


class Review(models.Model):
    """Verified 1-5 star review left by a Buyer after an Order is delivered."""

    order = models.ForeignKey(
        "market.Order",
        on_delete=models.CASCADE,
        related_name="reviews",
    )
    reviewer = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="reviews_given",
    )
    seller = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="reviews_received",
    )
    rating = models.PositiveSmallIntegerField()
    comment = models.CharField(max_length=300, blank=True, default="")
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        verbose_name = _("Review")
        verbose_name_plural = _("Reviews")
        ordering = ["-created_at"]
        constraints = [
            models.CheckConstraint(condition=Q(rating__gte=1) & Q(rating__lte=5), name="review_rating_1_to_5"),
            models.UniqueConstraint(fields=["order", "reviewer"], name="unique_review_per_order_reviewer"),
        ]

    def __str__(self) -> str:
        return f"{self.rating}★ by {self.reviewer.username} for {self.seller.username}"
