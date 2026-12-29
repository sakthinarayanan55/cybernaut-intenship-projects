"""Forms for managing Farm Units/Sheds, Livestock Batches, and Farm Equipment."""
from django import forms
from django.utils.translation import gettext_lazy as _

from core.uploads import encode_uploaded_photo
from farm_ops.models import (
    DEFAULT_FARM_OPS_CONFIG,
    FARM_OPS_CONFIG,
    EquipmentType,
    FarmEquipment,
    FarmUnit,
    HealthStatus,
    LivestockBatch,
    UnitType,
)


class FarmUnitForm(forms.ModelForm):
    class Meta:
        model = FarmUnit
        fields = ("name", "unit_type", "capacity", "area_sqft", "village_area", "notes")
        labels = {
            "name": _("Unit / Shed / Pond Name"),
            "unit_type": _("Unit Type"),
            "capacity": _("Capacity (animals / birds / fish)"),
            "area_sqft": _("Area (sq.ft)"),
            "village_area": _("Village / Farm Location"),
            "notes": _("Notes (optional)"),
        }
        widgets = {
            "name": forms.TextInput(attrs={"class": "uu-input", "placeholder": _("e.g. Broiler Shed A / North Pond")}),
            "unit_type": forms.Select(attrs={"class": "uu-input"}),
            "capacity": forms.NumberInput(attrs={"class": "uu-input", "min": "1"}),
            "area_sqft": forms.NumberInput(attrs={"class": "uu-input", "step": "1", "min": "1"}),
            "village_area": forms.TextInput(attrs={"class": "uu-input", "list": "uu-village-options"}),
            "notes": forms.TextInput(attrs={"class": "uu-input"}),
        }

    def __init__(self, *args, farm_type: str = "", **kwargs):
        super().__init__(*args, **kwargs)
        cfg = FARM_OPS_CONFIG.get(farm_type, DEFAULT_FARM_OPS_CONFIG)
        self.fields["unit_type"].initial = cfg["default_unit_type"]


class LivestockBatchForm(forms.ModelForm):
    class Meta:
        model = LivestockBatch
        fields = ("unit", "batch_name", "count", "daily_feed_kg", "health_status", "notes")
        labels = {
            "unit": _("Unit / Shed / Pond"),
            "batch_name": _("Animal / Bird / Fish Batch Name"),
            "count": _("Total Count"),
            "daily_feed_kg": _("Daily Feed (kg)"),
            "health_status": _("Health Status"),
            "notes": _("Notes (optional)"),
        }
        widgets = {
            "unit": forms.Select(attrs={"class": "uu-input"}),
            "batch_name": forms.TextInput(attrs={"class": "uu-input", "list": "uu-batch-options"}),
            "count": forms.NumberInput(attrs={"class": "uu-input", "min": "0"}),
            "daily_feed_kg": forms.NumberInput(attrs={"class": "uu-input", "step": "0.50", "min": "0"}),
            "health_status": forms.Select(attrs={"class": "uu-input"}),
            "notes": forms.TextInput(attrs={"class": "uu-input"}),
        }

    def __init__(self, *args, owner=None, farm_type: str = "", **kwargs):
        super().__init__(*args, **kwargs)
        if owner is not None:
            self.fields["unit"].queryset = FarmUnit.objects.filter(owner=owner)
        cfg = FARM_OPS_CONFIG.get(farm_type, DEFAULT_FARM_OPS_CONFIG)
        self.stock_examples = cfg["stock_examples"]


class FarmEquipmentForm(forms.ModelForm):
    photo_file = forms.FileField(
        label=_("Equipment photo (optional)"),
        required=False,
        widget=forms.ClearableFileInput(
            attrs={
                "class": "uu-input",
                "accept": "image/jpeg,image/png,image/webp",
                "data-photo-input": "equip",
            }
        ),
    )
    photo_data_url = forms.CharField(
        required=False,
        widget=forms.HiddenInput(attrs={"data-photo-hidden": "equip"}),
    )

    class Meta:
        model = FarmEquipment
        fields = ("unit", "name", "equipment_type", "quantity", "capacity_label", "is_running", "notes")
        labels = {
            "unit": _("Installed Unit / Shed / Pond"),
            "name": _("Equipment Name"),
            "equipment_type": _("Equipment Type"),
            "quantity": _("Quantity (how many units)"),
            "capacity_label": _("Capacity / Power (e.g. 50 kg hopper, 2 HP)"),
            "is_running": _("Currently Running (ON)"),
            "notes": _("Notes (optional)"),
        }
        widgets = {
            "unit": forms.Select(attrs={"class": "uu-input"}),
            "name": forms.TextInput(attrs={"class": "uu-input", "placeholder": _("e.g. Auto Food Distributor #1")}),
            "equipment_type": forms.Select(attrs={"class": "uu-input"}),
            "quantity": forms.NumberInput(attrs={"class": "uu-input", "min": "1"}),
            "capacity_label": forms.TextInput(attrs={"class": "uu-input", "placeholder": _("e.g. 50 kg hopper / 2 HP")}),
            "notes": forms.TextInput(attrs={"class": "uu-input"}),
        }

    def __init__(self, *args, owner=None, farm_type: str = "", **kwargs):
        super().__init__(*args, **kwargs)
        if owner is not None:
            self.fields["unit"].queryset = FarmUnit.objects.filter(owner=owner)
        cfg = FARM_OPS_CONFIG.get(farm_type, DEFAULT_FARM_OPS_CONFIG)
        allowed = cfg["equip_choices"]
        choice_map = dict(EquipmentType.choices)
        self.fields["equipment_type"].choices = [(c, choice_map[c]) for c in allowed]

    def clean(self):
        cleaned = super().clean()
        uploaded = cleaned.get("photo_file")
        data_url = cleaned.get("photo_data_url", "")
        cleaned["encoded_photo"] = encode_uploaded_photo(uploaded, data_url) if (uploaded or data_url) else ""
        return cleaned
