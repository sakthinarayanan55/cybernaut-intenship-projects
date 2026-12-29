"""Forms for Waste Store sorting, feed-safe waste requests, manure listings, and manure orders."""
from decimal import Decimal

from django import forms
from django.utils.translation import gettext_lazy as _

from core.uploads import encode_uploaded_photo
from waste.models import (
    FARM_TYPE_PRODUCTS,
    ManureListing,
    ManureType,
    ProductUnit,
    WasteDisposition,
    get_foreign_product_codes,
)

ANIMAL_CHOICES = [
    ("poultry", _("Chicken (Poultry)")),
    ("goat", _("Goat")),
    ("fish", _("Fish")),
    ("cattle", _("Cow (Cattle)")),
    ("duck", _("Duck")),
]


class WasteSortForm(forms.Form):
    disposition = forms.ChoiceField(
        label=_("Sorting decision"),
        choices=[
            (WasteDisposition.FEED_SAFE, _("Feed-safe")),
            (WasteDisposition.COMPOST_ONLY, _("Compost only")),
        ],
        widget=forms.Select(attrs={"class": "uu-input", "id": "id_disposition"}),
    )
    suitable_animals = forms.MultipleChoiceField(
        label=_("Suitable animal types (required for Feed-safe)"),
        choices=ANIMAL_CHOICES,
        required=False,
        widget=forms.CheckboxSelectMultiple(),
    )
    mark_composted = forms.BooleanField(
        label=_("Mark as already composted"),
        required=False,
    )
    note = forms.CharField(
        label=_("Quality check note"),
        max_length=255,
        required=False,
        widget=forms.TextInput(attrs={"class": "uu-input"}),
    )


class FarmRequestForm(forms.Form):
    qty_kg = forms.DecimalField(
        label=_("Quantity to request (kg)"),
        max_digits=10,
        decimal_places=2,
        min_value=Decimal("0.50"),
        widget=forms.NumberInput(attrs={"class": "uu-input", "step": "0.50", "min": "0.50"}),
    )
    drop_area = forms.CharField(
        label=_("Farm / delivery area"),
        max_length=120,
        widget=forms.TextInput(attrs={"class": "uu-input"}),
    )
    note = forms.CharField(
        label=_("Note (optional)"),
        max_length=255,
        required=False,
        widget=forms.TextInput(attrs={"class": "uu-input"}),
    )
    idempotency_key = forms.CharField(widget=forms.HiddenInput(), max_length=64)


class ManureListingForm(forms.ModelForm):
    manure_type = forms.CharField(
        label=_("Product / Manure type (select or type)"),
        max_length=60,
        widget=forms.TextInput(
            attrs={
                "class": "uu-input",
                "list": "uu-manure-options",
                "placeholder": _("Select or type e.g. Cattle manure / Vermicompost"),
                "autocomplete": "off",
            }
        ),
    )
    photo_file = forms.FileField(
        label=_("Upload real photo of your product (optional)"),
        required=False,
        widget=forms.ClearableFileInput(
            attrs={
                "class": "uu-input",
                "accept": "image/jpeg,image/png,image/webp",
                "data-photo-input": "manure",
            }
        ),
    )
    photo_data_url = forms.CharField(required=False, widget=forms.HiddenInput(attrs={"data-photo-hidden": "manure"}))

    class Meta:
        model = ManureListing
        fields = ("manure_type", "unit", "price_per_kg", "initial_qty_kg", "village_area", "notes")
        labels = {
            "manure_type": _("Product / Manure type (select or type)"),
            "unit": _("Unit"),
            "price_per_kg": _("Your price per unit (₹)"),
            "initial_qty_kg": _("Available quantity"),
            "village_area": _("Village or farm area (select or type)"),
            "notes": _("Notes (optional)"),
        }
        widgets = {
            "unit": forms.Select(attrs={"class": "uu-input"}),
            "price_per_kg": forms.NumberInput(attrs={"class": "uu-input", "list": "uu-manure-price-presets", "step": "0.50", "min": "0.01"}),
            "initial_qty_kg": forms.NumberInput(attrs={"class": "uu-input", "list": "uu-manure-qty-presets", "step": "1", "min": "1"}),
            "village_area": forms.TextInput(attrs={"class": "uu-input", "list": "uu-village-options"}),
            "notes": forms.TextInput(attrs={"class": "uu-input"}),
        }

    def __init__(self, *args, farm_animal_type: str = "", **kwargs):
        super().__init__(*args, **kwargs)
        # Strictly show ONLY products belonging to the owner's registered farm type
        self.farm_animal_type = farm_animal_type or ""
        self.foreign_codes = get_foreign_product_codes(self.farm_animal_type)
        farm_products = FARM_TYPE_PRODUCTS.get(self.farm_animal_type, [])
        if farm_products:
            self.manure_options = list(farm_products)
            examples = " / ".join(str(lbl) for _, lbl in farm_products[:2])
            self.fields["manure_type"].widget.attrs["placeholder"] = _(
                "Select or type e.g. %(examples)s"
            ) % {"examples": examples}
        else:
            self.manure_options = list(ManureType.choices)
        self.fields["unit"].choices = ProductUnit.choices

    def clean_manure_type(self):
        raw = (self.cleaned_data.get("manure_type") or "").strip()
        if not raw:
            raise forms.ValidationError(_("Please select or type a product type."))
        # Map known display labels back to canonical keys if selected
        resolved = raw
        for key, label in self.manure_options:
            if raw.lower() in (key.lower(), str(label).lower()):
                resolved = key
                break
        else:
            for key, label in ManureType.choices:
                if raw.lower() in (key.lower(), str(label).lower()):
                    resolved = key
                    break
        if resolved in self.foreign_codes:
            raise forms.ValidationError(
                _("This product does not belong to your registered farm type. Please list only your own farm's products.")
            )
        return resolved[:20]

    def clean(self):
        cleaned = super().clean()
        uploaded = cleaned.get("photo_file")
        data_url = cleaned.get("photo_data_url", "")
        if uploaded or data_url:
            cleaned["encoded_photo"] = encode_uploaded_photo(uploaded, data_url)
        else:
            cleaned["encoded_photo"] = ""
        return cleaned


class ManureOrderForm(forms.Form):
    qty_kg = forms.DecimalField(
        label=_("Quantity to order (kg)"),
        max_digits=10,
        decimal_places=2,
        min_value=Decimal("1.00"),
        widget=forms.NumberInput(attrs={"class": "uu-input", "step": "1", "min": "1"}),
    )
    drop_area = forms.CharField(
        label=_("Delivery / farm area"),
        max_length=120,
        widget=forms.TextInput(attrs={"class": "uu-input"}),
    )
    note = forms.CharField(
        label=_("Note (optional)"),
        max_length=255,
        required=False,
        widget=forms.TextInput(attrs={"class": "uu-input"}),
    )
    idempotency_key = forms.CharField(widget=forms.HiddenInput(), max_length=64)
