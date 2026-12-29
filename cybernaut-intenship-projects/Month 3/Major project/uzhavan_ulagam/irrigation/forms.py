"""Forms for farmer land plots, irrigation motors (with optional photo upload), and cultivations."""
from django import forms
from django.utils.translation import gettext_lazy as _

from core.models import Vegetable
from core.uploads import encode_uploaded_photo
from irrigation.models import (
    CropCultivation,
    CultivationStatus,
    FarmLand,
    IrrigationMethod,
    IrrigationMotor,
    MotorType,
    WaterSource,
)

SOIL_TYPE_PRESETS = [
    "Red Loam",
    "Black Soil",
    "Clay Loam",
    "Sandy Loam",
    "Alluvial Soil",
]

EXTRA_CROP_PRESETS = [
    "Paddy",
    "Sugarcane",
    "Banana",
    "Coconut",
    "Turmeric",
    "Cotton",
    "Groundnut",
    "Maize",
]


class FarmLandForm(forms.ModelForm):
    class Meta:
        model = FarmLand
        fields = ("name", "area_acres", "village_area", "soil_type", "water_source", "notes")
        labels = {
            "name": _("Land / plot name"),
            "area_acres": _("Land area (acres)"),
            "village_area": _("Village or area (select or type)"),
            "soil_type": _("Soil type (select or type)"),
            "water_source": _("Water source"),
            "notes": _("Notes (optional)"),
        }
        widgets = {
            "name": forms.TextInput(attrs={"class": "uu-input", "placeholder": _("e.g. North Borewell Plot")}),
            "area_acres": forms.NumberInput(attrs={"class": "uu-input", "list": "uu-acre-presets", "step": "0.25", "min": "0.01", "placeholder": "e.g. 2.5"}),
            "village_area": forms.TextInput(attrs={"class": "uu-input", "list": "uu-village-options", "placeholder": _("Select or type village")}),
            "soil_type": forms.TextInput(attrs={"class": "uu-input", "list": "uu-soil-options", "placeholder": _("e.g. Red Loam / Black Soil")}),
            "water_source": forms.Select(attrs={"class": "uu-input"}),
            "notes": forms.TextInput(attrs={"class": "uu-input"}),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["water_source"].choices = WaterSource.choices
        self.soil_options = SOIL_TYPE_PRESETS


class IrrigationMotorForm(forms.ModelForm):
    photo_file = forms.FileField(
        label=_("Upload real photo of your motor (optional)"),
        required=False,
        widget=forms.ClearableFileInput(
            attrs={
                "class": "uu-input",
                "accept": "image/jpeg,image/png,image/webp",
                "data-photo-input": "motor",
            }
        ),
        help_text=_("If skipped, our realistic pump motor photo will be shown automatically."),
    )
    photo_data_url = forms.CharField(required=False, widget=forms.HiddenInput(attrs={"data-photo-hidden": "motor"}))

    class Meta:
        model = IrrigationMotor
        fields = ("land", "name", "motor_type", "hp_rating", "is_running", "notes")
        labels = {
            "land": _("Land plot"),
            "name": _("Motor name / number"),
            "motor_type": _("Motor type"),
            "hp_rating": _("Power rating (HP)"),
            "is_running": _("Currently running ON"),
            "notes": _("Notes (optional)"),
        }
        widgets = {
            "land": forms.Select(attrs={"class": "uu-input"}),
            "name": forms.TextInput(attrs={"class": "uu-input", "placeholder": _("e.g. Borewell Pump #1")}),
            "motor_type": forms.Select(attrs={"class": "uu-input"}),
            "hp_rating": forms.NumberInput(attrs={"class": "uu-input", "list": "uu-hp-presets", "step": "0.5", "min": "0.25", "placeholder": "e.g. 5"}),
            "is_running": forms.CheckboxInput(),
            "notes": forms.TextInput(attrs={"class": "uu-input"}),
        }

    def __init__(self, *args, farmer=None, **kwargs):
        super().__init__(*args, **kwargs)
        if farmer is not None:
            self.fields["land"].queryset = FarmLand.objects.filter(farmer=farmer)
        else:
            self.fields["land"].queryset = FarmLand.objects.none()
        self.fields["motor_type"].choices = MotorType.choices

    def clean(self):
        cleaned = super().clean()
        uploaded = cleaned.get("photo_file")
        data_url = cleaned.get("photo_data_url", "")
        cleaned["encoded_photo"] = encode_uploaded_photo(uploaded, data_url) if (uploaded or data_url) else ""
        return cleaned


class CropCultivationForm(forms.ModelForm):
    class Meta:
        model = CropCultivation
        fields = ("land", "crop_name", "area_acres", "irrigation_method", "planted_date", "expected_harvest_date", "status", "notes")
        labels = {
            "land": _("Land plot"),
            "crop_name": _("Crop / cultivation (select or type)"),
            "area_acres": _("Cultivated area (acres)"),
            "irrigation_method": _("Irrigation method"),
            "planted_date": _("Planted date"),
            "expected_harvest_date": _("Expected harvest date"),
            "status": _("Crop status"),
            "notes": _("Notes (optional)"),
        }
        widgets = {
            "land": forms.Select(attrs={"class": "uu-input"}),
            "crop_name": forms.TextInput(attrs={"class": "uu-input", "list": "uu-crop-options", "placeholder": _("Select or type e.g. Tomato / Paddy / Sugarcane")}),
            "area_acres": forms.NumberInput(attrs={"class": "uu-input", "list": "uu-acre-presets", "step": "0.25", "min": "0.01", "placeholder": "e.g. 1.5"}),
            "irrigation_method": forms.Select(attrs={"class": "uu-input"}),
            "planted_date": forms.DateInput(attrs={"class": "uu-input", "type": "date"}),
            "expected_harvest_date": forms.DateInput(attrs={"class": "uu-input", "type": "date"}),
            "status": forms.Select(attrs={"class": "uu-input"}),
            "notes": forms.TextInput(attrs={"class": "uu-input"}),
        }

    def __init__(self, *args, farmer=None, **kwargs):
        super().__init__(*args, **kwargs)
        if farmer is not None:
            self.fields["land"].queryset = FarmLand.objects.filter(farmer=farmer)
        else:
            self.fields["land"].queryset = FarmLand.objects.none()
        self.fields["irrigation_method"].choices = IrrigationMethod.choices
        self.fields["status"].choices = CultivationStatus.choices
        veg_names = list(Vegetable.objects.filter(is_active=True).values_list("name_en", flat=True))
        self.crop_options = sorted(set(veg_names) | set(EXTRA_CROP_PRESETS))
