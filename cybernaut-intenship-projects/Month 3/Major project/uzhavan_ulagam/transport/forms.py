"""Forms for vehicle registration and direct vehicle booking."""
import uuid
from datetime import date
from decimal import Decimal

from django import forms
from django.utils.translation import gettext_lazy as _

from transport.models import Vehicle, VehicleType


class VehicleForm(forms.ModelForm):
    class Meta:
        model = Vehicle
        fields = (
            "name",
            "vehicle_number",
            "vehicle_type",
            "capacity_kg",
            "rent_per_10km",
            "base_fare",
            "location",
            "description",
            "is_available",
        )
        widgets = {
            "name": forms.TextInput(attrs={"class": "uu-input", "placeholder": "e.g. Mahindra Bolero Pickup"}),
            "vehicle_number": forms.TextInput(attrs={"class": "uu-input", "placeholder": "TN-38-UU-4455"}),
            "vehicle_type": forms.Select(attrs={"class": "uu-input"}),
            "capacity_kg": forms.NumberInput(attrs={"class": "uu-input", "list": "uu-capacity-presets", "min": "10", "step": "10"}),
            "rent_per_10km": forms.NumberInput(attrs={"class": "uu-input", "list": "uu-rent-presets", "min": "0", "step": "10"}),
            "base_fare": forms.NumberInput(attrs={"class": "uu-input", "list": "uu-rent-presets", "min": "0", "step": "10"}),
            "location": forms.TextInput(attrs={"class": "uu-input", "list": "uu-village-options", "placeholder": "e.g. Ukkadam Hub"}),
            "description": forms.TextInput(attrs={"class": "uu-input", "placeholder": "Optional details"}),
            "is_available": forms.CheckboxInput(),
        }

    def clean_vehicle_number(self):
        return self.cleaned_data["vehicle_number"].strip().upper()


class VehicleBookingForm(forms.Form):
    pickup_location = forms.CharField(
        label=_("Pickup location"),
        max_length=160,
        widget=forms.TextInput(attrs={"class": "uu-input", "list": "uu-village-options", "placeholder": _("Village / Farm pickup point")}),
    )
    drop_location = forms.CharField(
        label=_("Drop location"),
        max_length=160,
        widget=forms.TextInput(attrs={"class": "uu-input", "list": "uu-village-options", "placeholder": _("Market / Delivery point")}),
    )
    distance_km = forms.DecimalField(
        label=_("Estimated distance (km)"),
        min_value=Decimal("1.00"),
        max_digits=8,
        decimal_places=2,
        initial=Decimal("10.00"),
        widget=forms.NumberInput(attrs={"class": "uu-input", "min": "1", "step": "1"}),
    )
    booking_date = forms.DateField(
        label=_("Booking date"),
        initial=date.today,
        widget=forms.DateInput(attrs={"class": "uu-input", "type": "date"}),
    )
    duration_days = forms.IntegerField(
        label=_("Duration (days)"),
        min_value=1,
        max_value=30,
        initial=1,
        widget=forms.NumberInput(attrs={"class": "uu-input", "min": "1", "max": "30"}),
    )
    cargo_description = forms.CharField(
        label=_("Cargo / purpose"),
        max_length=200,
        required=False,
        widget=forms.TextInput(attrs={"class": "uu-input", "placeholder": _("e.g. Fresh tomatoes, manure bags")}),
    )
    idempotency_key = forms.CharField(
        widget=forms.HiddenInput(),
        required=False,
    )

    def clean_idempotency_key(self):
        val = (self.cleaned_data.get("idempotency_key") or "").strip()
        return val or f"vbk-{uuid.uuid4().hex}"
