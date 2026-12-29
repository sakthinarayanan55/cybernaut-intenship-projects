"""Forms for creating vegetable listings (with optional photo upload) and booking orders."""
from decimal import Decimal

from django import forms
from django.utils.translation import gettext_lazy as _

from core.models import Vegetable
from core.uploads import encode_uploaded_photo
from market.models import Listing, QualityGrade


class ListingForm(forms.ModelForm):
    """Farmer sets own vegetable (select OR type new), quality grade, quantity, price per kg, and optional photo."""

    vegetable_name = forms.CharField(
        label=_("Vegetable (select or type new)"),
        max_length=80,
        widget=forms.TextInput(
            attrs={
                "class": "uu-input",
                "list": "uu-veg-options",
                "placeholder": _("Select or type e.g. Tomato / தக்காளி / Drumstick"),
                "autocomplete": "off",
            }
        ),
    )
    photo_file = forms.FileField(
        label=_("Upload real photo of your vegetable (optional)"),
        required=False,
        widget=forms.ClearableFileInput(
            attrs={
                "class": "uu-input",
                "accept": "image/jpeg,image/png,image/webp",
                "data-photo-input": "listing",
            }
        ),
        help_text=_("If skipped, our realistic photo of this vegetable will be used automatically."),
    )
    photo_data_url = forms.CharField(required=False, widget=forms.HiddenInput(attrs={"data-photo-hidden": "listing"}))

    class Meta:
        model = Listing
        fields = (
            "grade",
            "price_per_kg",
            "initial_qty_kg",
            "village_area",
            "notes",
        )
        labels = {
            "grade": _("Quality grade"),
            "price_per_kg": _("Your price per kg (₹)"),
            "initial_qty_kg": _("Quantity (kg)"),
            "village_area": _("Village or pickup area (select or type)"),
            "notes": _("Notes (optional)"),
        }
        widgets = {
            "grade": forms.Select(attrs={"class": "uu-input"}),
            "price_per_kg": forms.NumberInput(
                attrs={"class": "uu-input", "list": "uu-price-presets", "step": "0.50", "min": "0.01", "placeholder": "e.g. 32.00"}
            ),
            "initial_qty_kg": forms.NumberInput(
                attrs={"class": "uu-input", "list": "uu-qty-presets", "step": "0.50", "min": "0.50", "placeholder": "e.g. 50"}
            ),
            "village_area": forms.TextInput(
                attrs={"class": "uu-input", "list": "uu-village-options", "placeholder": _("Select or type village")}
            ),
            "notes": forms.TextInput(attrs={"class": "uu-input"}),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.vegetable_options = list(Vegetable.objects.filter(is_active=True).order_by("name_en"))
        self.fields["grade"].choices = QualityGrade.choices
        ordered = ["vegetable_name", "grade", "price_per_kg", "initial_qty_kg", "village_area", "notes", "photo_file", "photo_data_url"]
        self.order_fields(ordered)
        if self.instance and self.instance.pk and self.instance.vegetable_id:
            self.initial["vegetable_name"] = self.instance.vegetable.name_en

    def clean_vegetable_name(self):
        from django.utils.text import slugify

        raw = (self.cleaned_data.get("vegetable_name") or "").strip()
        if not raw:
            raise forms.ValidationError(_("Please select or type a vegetable name."))
        existing = (
            Vegetable.objects.filter(name_en__iexact=raw).first()
            or Vegetable.objects.filter(name_ta__iexact=raw).first()
            or Vegetable.objects.filter(code__iexact=slugify(raw)).first()
        )
        if existing:
            self.cleaned_vegetable = existing
            return raw
        code = slugify(raw)[:36] or f"veg-{Vegetable.objects.count() + 1}"
        if Vegetable.objects.filter(code=code).exists():
            code = f"{code[:30]}-{Vegetable.objects.count() + 1}"
        veg = Vegetable.objects.create(
            code=code,
            name_en=raw,
            name_ta=raw,
            shelf_life_hours=48,
            image_path="images/vegetables/cabbage.jpg",
            is_active=True,
        )
        self.cleaned_vegetable = veg
        return raw

    def clean_price_per_kg(self):
        price = self.cleaned_data.get("price_per_kg")
        if price is None or price <= Decimal("0.00"):
            raise forms.ValidationError(_("Price per kg must be greater than zero."))
        return price

    def clean_initial_qty_kg(self):
        qty = self.cleaned_data.get("initial_qty_kg")
        if qty is None or qty <= Decimal("0.00"):
            raise forms.ValidationError(_("Quantity must be greater than zero."))
        if self.instance and self.instance.pk and qty < self.instance.reserved_qty_kg:
            raise forms.ValidationError(
                _("Quantity cannot be less than already reserved stock (%(res)s kg).")
                % {"res": self.instance.reserved_qty_kg}
            )
        return qty

    def clean(self):
        cleaned = super().clean()
        uploaded = cleaned.get("photo_file")
        data_url = cleaned.get("photo_data_url", "")
        if uploaded or data_url:
            cleaned["encoded_photo"] = encode_uploaded_photo(uploaded, data_url)
        else:
            cleaned["encoded_photo"] = ""
        return cleaned


class OrderBookingForm(forms.Form):
    """Booking form usable by Buyers, Animal Farm Owners, Farmers, and other logged-in roles."""

    qty_kg = forms.DecimalField(
        label=_("Quantity to book (kg)"),
        max_digits=10,
        decimal_places=2,
        min_value=Decimal("0.50"),
        widget=forms.NumberInput(attrs={"class": "uu-input", "step": "0.50", "min": "0.50"}),
    )
    drop_area = forms.CharField(
        label=_("Delivery / pickup point area"),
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

    def clean_qty_kg(self):
        qty = self.cleaned_data.get("qty_kg")
        if qty is None or qty <= Decimal("0.00"):
            raise forms.ValidationError(_("Quantity must be greater than zero."))
        return qty
