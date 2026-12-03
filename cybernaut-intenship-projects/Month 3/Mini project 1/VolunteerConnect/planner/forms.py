"""Validated server-side forms for authentication and role/zone-aware account creation."""
from django import forms
from django.conf import settings
from django.contrib.auth import get_user_model
from django.contrib.auth.password_validation import validate_password
from django.db import transaction

from .models import (
    AuditLog,
    PortalRole,
    ShiftRoleType,
    Volunteer,
    Zone,
    canonical_role_label,
    normalize_role_key,
)

User = get_user_model()


class PortalLoginForm(forms.Form):
    """Role-aware portal sign-in form."""

    portal_choice = forms.ChoiceField(
        required=False,
        choices=[
            ("auto", "All Roles (Auto Route)"),
            (PortalRole.VOLUNTEER, "Volunteer"),
            (PortalRole.ZONE_LEAD, "Team Leader (Zone Lead)"),
            (PortalRole.ORGANIZER, "Organizer"),
            (PortalRole.ADMIN, "Administrator"),
        ],
        initial="auto",
        widget=forms.HiddenInput(),
    )
    username = forms.CharField(
        max_length=150,
        widget=forms.TextInput(
            attrs={
                "placeholder": "Enter your username",
                "autocomplete": "username",
            }
        ),
    )
    password = forms.CharField(
        widget=forms.PasswordInput(
            attrs={
                "placeholder": "Enter your password",
                "autocomplete": "current-password",
            }
        ),
    )


class SyntheticVolunteerRegistrationForm(forms.Form):
    """Account creation form with Role and Zone selection."""

    username = forms.SlugField(
        max_length=60,
        help_text="Letters, numbers, underscores or hyphens only.",
        widget=forms.TextInput(attrs={"placeholder": "Choose a username"}),
    )
    display_name = forms.CharField(
        max_length=120,
        help_text="Display name only (no Aadhaar, address, financial, or health details).",
        widget=forms.TextInput(attrs={"placeholder": "Full display name"}),
    )
    portal_role = forms.ChoiceField(
        required=False,
        choices=[
            (PortalRole.VOLUNTEER, "Volunteer"),
            (PortalRole.ZONE_LEAD, "Team Leader (Zone Lead)"),
            (PortalRole.ORGANIZER, "Organizer"),
            (PortalRole.ADMIN, "Administrator"),
        ],
        initial=PortalRole.VOLUNTEER,
        label="Account Role",
    )
    zones = forms.ModelMultipleChoiceField(
        queryset=Zone.objects.filter(is_active=True),
        required=False,
        widget=forms.CheckboxSelectMultiple(),
        label="Assign Zone(s)",
    )
    custom_zone_name = forms.CharField(
        max_length=100,
        required=False,
        label="Or Type New Zone Name (Optional)",
        widget=forms.TextInput(attrs={"placeholder": "e.g. South Stage Gate"}),
    )
    approved_roles = forms.MultipleChoiceField(
        required=False,
        choices=[(label, label) for _, label in ShiftRoleType.choices],
        widget=forms.CheckboxSelectMultiple(),
        label="Shift Skill Roles",
    )
    custom_roles = forms.CharField(
        max_length=200,
        required=False,
        label="Custom Shift Role(s) (Optional, comma-separated)",
        widget=forms.TextInput(attrs={"placeholder": "e.g. Stage Audio, Crowd Escort"}),
    )
    password = forms.CharField(
        widget=forms.PasswordInput(attrs={"placeholder": "Minimum 8 characters"}),
    )
    confirm_password = forms.CharField(
        widget=forms.PasswordInput(attrs={"placeholder": "Re-enter password"}),
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["zones"].queryset = Zone.objects.filter(is_active=True).order_by("code")

    def clean_username(self):
        username = self.cleaned_data["username"].strip().lower()
        if User.objects.filter(username__iexact=username).exists():
            raise forms.ValidationError("This username is already registered.")
        return username

    def clean_display_name(self):
        name = self.cleaned_data["display_name"].strip()
        if len(name) < 2:
            raise forms.ValidationError("Display name must be at least 2 characters.")
        return name

    def clean_portal_role(self):
        chosen = (self.cleaned_data.get("portal_role") or "").strip() or PortalRole.VOLUNTEER
        if chosen not in PortalRole.values:
            raise forms.ValidationError("Select a valid account role.")
        # In strict production mode, public registration safely locks to Volunteer.
        if not (settings.DEBUG or getattr(settings, "DEMO_PORTAL_MODE", False)):
            return PortalRole.VOLUNTEER
        return chosen

    def clean(self):
        cleaned = super().clean()
        password = cleaned.get("password")
        confirm = cleaned.get("confirm_password")
        if password and confirm and password != confirm:
            self.add_error("confirm_password", "Passwords do not match.")
        if password:
            validate_password(password)
        return cleaned

    def save(self) -> Volunteer:
        chosen_role = self.cleaned_data.get("portal_role") or PortalRole.VOLUNTEER
        selected_zones = list(self.cleaned_data.get("zones") or [])
        custom_zone_name = (self.cleaned_data.get("custom_zone_name") or "").strip()

        raw_roles = list(self.cleaned_data.get("approved_roles") or [])
        custom_roles_raw = (self.cleaned_data.get("custom_roles") or "").strip()
        if custom_roles_raw:
            raw_roles.extend(r.strip() for r in custom_roles_raw.split(",") if r.strip())

        if not raw_roles:
            if chosen_role in {PortalRole.ADMIN, PortalRole.ORGANIZER}:
                raw_roles = [label for _, label in ShiftRoleType.choices]
            else:
                raw_roles = [ShiftRoleType.GENERAL_SUPPORT.label]

        deduped_roles = []
        seen = set()
        for r in raw_roles:
            lbl = canonical_role_label(r)
            norm = normalize_role_key(lbl)
            if lbl and norm not in seen:
                seen.add(norm)
                deduped_roles.append(lbl)

        with transaction.atomic():
            if custom_zone_name:
                existing_z = Zone.objects.filter(name__iexact=custom_zone_name).first()
                if existing_z:
                    selected_zones.append(existing_z)
                else:
                    created_z = Zone.objects.create(name=custom_zone_name)
                    selected_zones.append(created_z)

            user = User.objects.create_user(
                username=self.cleaned_data["username"],
                password=self.cleaned_data["password"],
                is_staff=(chosen_role == PortalRole.ADMIN),
                is_superuser=(chosen_role == PortalRole.ADMIN),
            )
            profile = Volunteer.objects.create(
                user=user,
                display_name=self.cleaned_data["display_name"],
                role=chosen_role,
                is_role_approved=True,
                approved_roles=deduped_roles,
            )
            if selected_zones:
                profile.assigned_zones.set(selected_zones)

            AuditLog.objects.create(
                actor=user,
                actor_username=user.username,
                actor_role=chosen_role,
                action="ACCOUNT_REGISTERED",
                target_type="Volunteer",
                target_id=profile.volunteer_code,
                old_state={},
                new_state={
                    "volunteer_code": profile.volunteer_code,
                    "role": chosen_role,
                    "zones": [z.code for z in selected_zones],
                    "approved_roles": deduped_roles,
                },
                result=AuditLog.Result.ACCEPTED,
                reason=f"Registered {profile.get_role_display()} account @{user.username}",
            )
            return profile
