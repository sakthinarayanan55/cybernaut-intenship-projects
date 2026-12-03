"""Normalized relational models for VolunteerConnect - Live Shift Planner."""
import re

from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.validators import MinValueValidator, RegexValidator
from django.db import models
from django.db.models import F, Q

PREDICTABLE_CODE_VALIDATOR = RegexValidator(
    regex=r"^[A-Z]{1,6}-\d{1,6}$",
    message="Code must follow PREFIX-DIGITS format (e.g. Z-01, EVT-001, SHF-001).",
)


def next_predictable_code(model_cls, field_name: str, prefix: str, width: int = 3) -> str:
    """Generate the next sequential predictable ID inside an active transaction."""
    pattern = re.compile(rf"^{re.escape(prefix)}-(\d+)$")
    max_num = 0
    for code in model_cls.objects.values_list(field_name, flat=True):
        if not code:
            continue
        match = pattern.match(code)
        if match:
            max_num = max(max_num, int(match.group(1)))
    return f"{prefix}-{max_num + 1:0{width}d}"


class PortalRole(models.TextChoices):
    VOLUNTEER = "volunteer", "Volunteer"
    ZONE_LEAD = "zone_lead", "Team Leader (Zone Lead)"
    ORGANIZER = "organizer", "Organizer"
    ADMIN = "admin", "Administrator"


class ShiftRoleType(models.TextChoices):
    GENERAL_SUPPORT = "general_support", "General Support"
    REGISTRATION = "registration", "Registration Desk"
    LOGISTICS = "logistics", "Logistics & Dispatch"
    FIRST_AID = "first_aid", "Medical & First Aid"
    CROWD_CARE = "crowd_care", "Crowd & Zone Care"


def normalize_role_key(value: str) -> str:
    """Normalize built-in or manually typed role names for matching."""
    cleaned = re.sub(r"[\s_-]+", " ", (value or "").strip()).lower()
    aliases = {
        "registration desk": "registration",
        "logistics & dispatch": "logistics",
        "logistics dispatch": "logistics",
        "medical & first aid": "first aid",
        "medical first aid": "first aid",
        "crowd & zone care": "crowd care",
        "crowd zone care": "crowd care",
    }
    return aliases.get(cleaned, cleaned)


def canonical_role_label(value: str) -> str:
    """Return a clean human-readable label for preset or custom typed shift roles."""
    raw = re.sub(r"\s+", " ", (value or "").strip())
    if not raw:
        return ""
    preset_map = dict(ShiftRoleType.choices)
    if raw in preset_map:
        return preset_map[raw]
    norm = normalize_role_key(raw)
    for key, label in ShiftRoleType.choices:
        if normalize_role_key(key) == norm or normalize_role_key(label) == norm:
            return label
    return raw


class TimeStampedModel(models.Model):
    """Abstract base model with automatic creation and update timestamps."""

    created_at = models.DateTimeField(auto_now_add=True, db_index=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        abstract = True


class Zone(TimeStampedModel):
    """Operational zone or venue area where volunteer shifts take place."""

    code = models.CharField(
        max_length=16,
        unique=True,
        validators=[PREDICTABLE_CODE_VALIDATOR],
    )
    name = models.CharField(max_length=100, unique=True)
    description = models.TextField(blank=True)
    is_active = models.BooleanField(default=True)

    class Meta:
        ordering = ["code"]

    def save(self, *args, **kwargs):
        if not self.code:
            self.code = next_predictable_code(Zone, "code", "Z", width=2)
        super().save(*args, **kwargs)

    def __str__(self) -> str:
        return f"{self.code} · {self.name}"


class Volunteer(TimeStampedModel):
    """Synthetic participant profile with portal role and approved shift skills."""

    user = models.OneToOneField(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="profile",
    )
    volunteer_code = models.CharField(
        max_length=20,
        unique=True,
        validators=[PREDICTABLE_CODE_VALIDATOR],
    )
    display_name = models.CharField(max_length=120)
    role = models.CharField(
        max_length=20,
        choices=PortalRole.choices,
        default=PortalRole.VOLUNTEER,
        db_index=True,
    )
    is_role_approved = models.BooleanField(default=False)
    approved_roles = models.JSONField(default=list, blank=True)
    assigned_zones = models.ManyToManyField(
        Zone,
        blank=True,
        related_name="zone_leads",
    )
    is_active_member = models.BooleanField(default=True)

    class Meta:
        ordering = ["volunteer_code"]

    def clean(self):
        if not isinstance(self.approved_roles, list):
            raise ValidationError({"approved_roles": "Approved roles must be a list."})
        for role_item in self.approved_roles:
            if not isinstance(role_item, str) or not role_item.strip() or len(role_item.strip()) > 64:
                raise ValidationError({"approved_roles": "Each role name must be 1 to 64 characters."})

    def save(self, *args, **kwargs):
        if not self.volunteer_code:
            self.volunteer_code = next_predictable_code(Volunteer, "volunteer_code", "VOL", width=3)
        if not self.display_name and self.user_id:
            self.display_name = self.user.get_full_name() or self.user.username
        super().save(*args, **kwargs)

    def has_approved_shift_role(self, required_role: str) -> bool:
        """Check whether this participant is approved for the requested shift role."""
        if not self.is_role_approved:
            return False
        target_norm = normalize_role_key(required_role)
        if not target_norm:
            return False
        approved_norms = {normalize_role_key(r) for r in (self.approved_roles or []) if r}
        return target_norm in approved_norms

    def approved_roles_display(self) -> list[str]:
        seen = set()
        labels = []
        for r in (self.approved_roles or []):
            label = canonical_role_label(r)
            if label and label not in seen:
                seen.add(label)
                labels.append(label)
        return labels

    def __str__(self) -> str:
        return f"{self.volunteer_code} · {self.display_name} ({self.get_role_display()})"


class Event(TimeStampedModel):
    """Community event grouping coordinated shifts."""

    class Status(models.TextChoices):
        PLANNED = "planned", "Planned"
        ACTIVE = "active", "Active"
        COMPLETED = "completed", "Completed"
        CANCELLED = "cancelled", "Cancelled"

    code = models.CharField(
        max_length=20,
        unique=True,
        validators=[PREDICTABLE_CODE_VALIDATOR],
    )
    title = models.CharField(max_length=150)
    summary = models.TextField(blank=True)
    event_date = models.DateField(db_index=True)
    status = models.CharField(
        max_length=20,
        choices=Status.choices,
        default=Status.ACTIVE,
        db_index=True,
    )
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="created_events",
    )

    class Meta:
        ordering = ["event_date", "code"]

    def save(self, *args, **kwargs):
        if not self.code:
            self.code = next_predictable_code(Event, "code", "EVT", width=3)
        super().save(*args, **kwargs)

    def __str__(self) -> str:
        return f"{self.code} · {self.title}"


class Shift(TimeStampedModel):
    """Time-bounded shift with capacity, required role, and optimistic version lock."""

    class Status(models.TextChoices):
        DRAFT = "draft", "Draft"
        PUBLISHED = "published", "Published"
        CANCELLED = "cancelled", "Cancelled"
        COMPLETED = "completed", "Completed"

    code = models.CharField(
        max_length=20,
        unique=True,
        validators=[PREDICTABLE_CODE_VALIDATOR],
    )
    event = models.ForeignKey(Event, on_delete=models.CASCADE, related_name="shifts")
    zone = models.ForeignKey(Zone, on_delete=models.PROTECT, related_name="shifts")
    title = models.CharField(max_length=150)
    required_role = models.CharField(
        max_length=64,
        default=ShiftRoleType.GENERAL_SUPPORT,
        db_index=True,
    )
    requires_role_approval = models.BooleanField(default=True)
    requires_signup_approval = models.BooleanField(default=False)
    start_time = models.DateTimeField(db_index=True)
    end_time = models.DateTimeField(db_index=True)
    capacity = models.PositiveIntegerField(validators=[MinValueValidator(1)])
    status = models.CharField(
        max_length=20,
        choices=Status.choices,
        default=Status.PUBLISHED,
        db_index=True,
    )
    version = models.PositiveIntegerField(default=1)
    notes = models.TextField(blank=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="created_shifts",
    )

    class Meta:
        ordering = ["start_time", "code"]
        constraints = [
            models.CheckConstraint(
                condition=Q(end_time__gt=F("start_time")),
                name="shift_end_after_start",
            ),
            models.CheckConstraint(
                condition=Q(capacity__gte=1),
                name="shift_capacity_at_least_one",
            ),
        ]

    def clean(self):
        if self.start_time and self.end_time and self.end_time <= self.start_time:
            raise ValidationError({"end_time": "Shift end time must be strictly after start time."})
        if self.capacity is not None and self.capacity < 1:
            raise ValidationError({"capacity": "Shift capacity must be at least 1."})

    def save(self, *args, **kwargs):
        if not self.code:
            self.code = next_predictable_code(Shift, "code", "SHF", width=3)
        super().save(*args, **kwargs)

    def get_required_role_display(self) -> str:
        return canonical_role_label(self.required_role)

    @property
    def confirmed_count(self) -> int:
        if hasattr(self, "_confirmed_count_cache"):
            return int(self._confirmed_count_cache)
        return self.signups.filter(status=Signup.Status.CONFIRMED).count()

    @property
    def pending_count(self) -> int:
        if hasattr(self, "_pending_count_cache"):
            return int(self._pending_count_cache)
        return self.signups.filter(status=Signup.Status.PENDING).count()

    @property
    def vacancies(self) -> int:
        return max(0, self.capacity - self.confirmed_count)

    @property
    def is_full(self) -> bool:
        return self.confirmed_count >= self.capacity

    @property
    def fill_percentage(self) -> int:
        if self.capacity <= 0:
            return 100
        return min(100, round((self.confirmed_count / self.capacity) * 100))

    def __str__(self) -> str:
        return f"{self.code} · {self.title}"


class Signup(TimeStampedModel):
    """Volunteer assignment or request for a specific shift."""

    class Status(models.TextChoices):
        PENDING = "pending", "Pending Approval"
        CONFIRMED = "confirmed", "Confirmed"
        REJECTED = "rejected", "Rejected"
        WITHDRAWN = "withdrawn", "Withdrawn"

    code = models.CharField(
        max_length=24,
        unique=True,
        validators=[PREDICTABLE_CODE_VALIDATOR],
    )
    shift = models.ForeignKey(Shift, on_delete=models.CASCADE, related_name="signups")
    volunteer = models.ForeignKey(Volunteer, on_delete=models.CASCADE, related_name="signups")
    status = models.CharField(
        max_length=20,
        choices=Status.choices,
        default=Status.CONFIRMED,
        db_index=True,
    )
    assigned_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="assigned_signups",
    )
    decision_note = models.CharField(max_length=255, blank=True)
    version = models.PositiveIntegerField(default=1)

    class Meta:
        ordering = ["-created_at", "code"]
        constraints = [
            models.UniqueConstraint(
                fields=["shift", "volunteer"],
                condition=Q(status__in=["pending", "confirmed"]),
                name="unique_active_signup_per_shift_volunteer",
            ),
        ]

    def save(self, *args, **kwargs):
        if not self.code:
            self.code = next_predictable_code(Signup, "code", "SIG", width=4)
        super().save(*args, **kwargs)

    def __str__(self) -> str:
        return f"{self.code} · {self.volunteer.volunteer_code} -> {self.shift.code} ({self.status})"


class Attendance(TimeStampedModel):
    """Live check-in and attendance record for a confirmed signup."""

    class Status(models.TextChoices):
        SCHEDULED = "scheduled", "Scheduled"
        CHECKED_IN = "checked_in", "Checked In"
        CHECKED_OUT = "checked_out", "Checked Out"
        NO_SHOW = "no_show", "No Show"
        CANCELLED = "cancelled", "Cancelled"

    code = models.CharField(
        max_length=24,
        unique=True,
        validators=[PREDICTABLE_CODE_VALIDATOR],
    )
    signup = models.OneToOneField(
        Signup,
        on_delete=models.CASCADE,
        related_name="attendance",
    )
    status = models.CharField(
        max_length=20,
        choices=Status.choices,
        default=Status.SCHEDULED,
        db_index=True,
    )
    checked_in_at = models.DateTimeField(null=True, blank=True)
    checked_out_at = models.DateTimeField(null=True, blank=True)
    recorded_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="recorded_attendance",
    )
    remarks = models.CharField(max_length=255, blank=True)

    class Meta:
        ordering = ["-updated_at", "code"]

    def save(self, *args, **kwargs):
        if not self.code:
            self.code = next_predictable_code(Attendance, "code", "ATT", width=4)
        super().save(*args, **kwargs)

    def __str__(self) -> str:
        return f"{self.code} · {self.signup.code} ({self.status})"


class Announcement(TimeStampedModel):
    """Schedule-change notice or operational coordination alert."""

    class Severity(models.TextChoices):
        INFO = "info", "Schedule Update"
        WARNING = "warning", "Capacity / Time Alert"
        URGENT = "urgent", "Urgent Notice"

    code = models.CharField(
        max_length=24,
        unique=True,
        validators=[PREDICTABLE_CODE_VALIDATOR],
    )
    title = models.CharField(max_length=150)
    message = models.TextField()
    severity = models.CharField(
        max_length=16,
        choices=Severity.choices,
        default=Severity.INFO,
        db_index=True,
    )
    event = models.ForeignKey(
        Event,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="announcements",
    )
    zone = models.ForeignKey(
        Zone,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="announcements",
    )
    shift = models.ForeignKey(
        Shift,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="announcements",
    )
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="announcements",
    )
    is_active = models.BooleanField(default=True)

    class Meta:
        ordering = ["-created_at", "-id"]

    def save(self, *args, **kwargs):
        if not self.code:
            self.code = next_predictable_code(Announcement, "code", "ANN", width=4)
        super().save(*args, **kwargs)

    def __str__(self) -> str:
        return f"{self.code} · {self.title}"


class AuditLog(models.Model):
    """Immutable audit record capturing accepted and rejected actions."""

    class Result(models.TextChoices):
        ACCEPTED = "accepted", "Accepted"
        REJECTED = "rejected", "Rejected"

    code = models.CharField(
        max_length=24,
        unique=True,
        validators=[PREDICTABLE_CODE_VALIDATOR],
    )
    actor = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="audit_logs",
    )
    actor_username = models.CharField(max_length=150)
    actor_role = models.CharField(max_length=32)
    action = models.CharField(max_length=64, db_index=True)
    target_type = models.CharField(max_length=40, db_index=True)
    target_id = models.CharField(max_length=40, db_index=True)
    old_state = models.JSONField(default=dict, blank=True)
    new_state = models.JSONField(default=dict, blank=True)
    result = models.CharField(max_length=16, choices=Result.choices, db_index=True)
    reason = models.CharField(max_length=300, blank=True)
    idempotency_key = models.CharField(max_length=80, blank=True)
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        ordering = ["-created_at", "-id"]

    def save(self, *args, **kwargs):
        if not self.code:
            self.code = next_predictable_code(AuditLog, "code", "AUD", width=5)
        super().save(*args, **kwargs)

    def __str__(self) -> str:
        return f"{self.code} · {self.action} ({self.result})"


class IdempotencyRecord(models.Model):
    """Tracks processed mutation keys to prevent duplicate side effects on retries."""

    key = models.CharField(max_length=80)
    actor = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="idempotency_records",
    )
    endpoint = models.CharField(max_length=120)
    payload_hash = models.CharField(max_length=64)
    status_code = models.PositiveIntegerField()
    response_data = models.JSONField(default=dict)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["key", "actor", "endpoint"],
                name="unique_idempotency_per_actor_endpoint",
            ),
        ]

    def __str__(self) -> str:
        return f"{self.endpoint} · {self.key[:16]}"


class LiveSyncState(models.Model):
    """Monotonic live state revision cursor used by connected dashboards."""

    revision = models.PositiveBigIntegerField(default=1)
    last_event_summary = models.CharField(max_length=255, default="Portal ready")
    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self) -> str:
        return f"Rev #{self.revision} · {self.last_event_summary}"

