"""Forms for login, vendor-verified registration (with business photo), and profile updates."""
from django import forms
from django.contrib.auth.forms import AuthenticationForm, UserCreationForm
from django.contrib.auth.models import User
from django.utils.translation import gettext_lazy as _

from core.models import AnimalType, Role, UserProfile, VerificationStatus
from core.uploads import encode_uploaded_photo

# Users cannot self-register as Admin
SELF_REGISTER_ROLES = [
    (Role.BUYER, _("Buyer")),
    (Role.FARMER, _("Farmer (Vegetable Seller)")),
    (Role.FARM_OWNER, _("Chicken / Goat / Fish / Cow / Duck Farm Owner")),
    (Role.TRANSPORTER, _("Transporter / Vehicle Owner")),
    (Role.WASTE_MANAGER, _("Wastage Manager")),
]

VENDOR_ROLES = {Role.FARMER, Role.FARM_OWNER, Role.TRANSPORTER, Role.WASTE_MANAGER}


class StyledLoginForm(AuthenticationForm):
    username = forms.CharField(
        label=_("Username"),
        widget=forms.TextInput(attrs={"class": "uu-input", "autocomplete": "username"}),
    )
    password = forms.CharField(
        label=_("Password"),
        widget=forms.PasswordInput(attrs={"class": "uu-input", "autocomplete": "current-password"}),
    )


class RegistrationForm(UserCreationForm):
    first_name = forms.CharField(
        label=_("Full / Display name"),
        max_length=80,
        widget=forms.TextInput(attrs={"class": "uu-input"}),
    )
    role = forms.ChoiceField(
        label=_("Account role"),
        choices=SELF_REGISTER_ROLES,
        widget=forms.Select(attrs={"class": "uu-input", "id": "id_role"}),
    )
    business_name = forms.CharField(
        label=_("Business / Farm name"),
        max_length=120,
        required=False,
        help_text=_("Required for all vendors (e.g. Murugan Poultry Farm, Siva Cargo)."),
        widget=forms.TextInput(attrs={"class": "uu-input", "placeholder": _("e.g. Lakshmi Poultry Farm")}),
    )
    village_area = forms.CharField(
        label=_("Village or business location"),
        max_length=120,
        widget=forms.TextInput(attrs={"class": "uu-input", "list": "uu-village-options"}),
    )
    contact_phone = forms.CharField(
        label=_("Contact phone number"),
        max_length=20,
        required=False,
        help_text=_("Required for all vendors so buyers & admin can verify you."),
        widget=forms.TextInput(attrs={"class": "uu-input", "placeholder": "e.g. 98765-00123"}),
    )
    farm_animal_type = forms.ChoiceField(
        label=_("Farm type (Chicken / Goat / Fish / Cow / Duck)"),
        choices=[
            ("", _("-- Select Farm Type --")),
            ("poultry", _("Chicken (Poultry)")),
            ("goat", _("Goat")),
            ("fish", _("Fish")),
            ("cattle", _("Cow (Cattle)")),
            ("duck", _("Duck")),
        ],
        required=False,
        help_text=_("You will only see details, dashboard, and products for your selected farm type."),
        widget=forms.Select(attrs={"class": "uu-input", "id": "id_farm_animal_type"}),
    )
    business_photo = forms.FileField(
        label=_("Clean photo of your business (Farm / Goats / Poultry / Fish Tank / Vehicle)"),
        required=False,
        help_text=_("Required for all vendor registrations. Admin will inspect this image before approving."),
        widget=forms.ClearableFileInput(
            attrs={
                "class": "uu-input",
                "accept": "image/jpeg,image/png,image/webp",
                "data-photo-input": "business",
            }
        ),
    )
    business_photo_data_url = forms.CharField(
        required=False,
        widget=forms.HiddenInput(attrs={"data-photo-hidden": "business"}),
    )

    class Meta:
        model = User
        fields = (
            "username",
            "first_name",
            "role",
            "business_name",
            "village_area",
            "contact_phone",
            "farm_animal_type",
        )
        widgets = {
            "username": forms.TextInput(attrs={"class": "uu-input", "autocomplete": "username"}),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["username"].label = _("Username")
        self.fields["username"].help_text = _("Use letters, digits, or @ . + - _ only (up to 150 characters).")
        self.fields["password1"].label = _("Password")
        self.fields["password1"].help_text = _("Use at least 8 characters and avoid common or numeric-only passwords.")
        self.fields["password2"].label = _("Confirm password")
        self.fields["password2"].help_text = _("Enter the same password again to confirm.")
        self.fields["password1"].widget.attrs.update({"class": "uu-input", "autocomplete": "new-password"})
        self.fields["password2"].widget.attrs.update({"class": "uu-input", "autocomplete": "new-password"})

    def clean(self):
        cleaned = super().clean()
        role = cleaned.get("role")
        animal = cleaned.get("farm_animal_type")
        phone = (cleaned.get("contact_phone") or "").strip()
        biz_name = (cleaned.get("business_name") or "").strip()
        uploaded = cleaned.get("business_photo")
        data_url = cleaned.get("business_photo_data_url", "")

        if role == Role.FARM_OWNER and not animal:
            self.add_error("farm_animal_type", _("Please select your farm type (Chicken, Goat, Fish, Cow, or Duck)."))
        if role != Role.FARM_OWNER:
            cleaned["farm_animal_type"] = ""

        encoded_photo = ""
        if uploaded or data_url:
            encoded_photo = encode_uploaded_photo(uploaded, data_url)
        cleaned["encoded_business_photo"] = encoded_photo

        # Enforce verification fields + business image for ALL non-buyer roles
        if role in VENDOR_ROLES:
            if not biz_name:
                self.add_error("business_name", _("Business / farm name is required for vendor registration."))
            if not phone:
                self.add_error("contact_phone", _("Contact phone number is required for vendor registration."))
            if not encoded_photo:
                self.add_error(
                    "business_photo",
                    _("Please upload a clean photo of your business (farm, goats, poultry, fish tanks, or vehicle) for admin verification."),
                )
        return cleaned

    def save(self, commit=True):
        user = super().save(commit=False)
        user.first_name = self.cleaned_data["first_name"]
        role = self.cleaned_data["role"]
        is_buyer = role == Role.BUYER
        if commit:
            user.save()
            UserProfile.objects.create(
                user=user,
                role=role,
                business_name=self.cleaned_data.get("business_name", ""),
                village_area=self.cleaned_data["village_area"],
                contact_phone=self.cleaned_data.get("contact_phone", ""),
                farm_animal_type=self.cleaned_data["farm_animal_type"],
                business_photo=self.cleaned_data.get("encoded_business_photo", ""),
                # Buyers can use immediately; all vendors wait for Admin approval
                is_verified=is_buyer,
                verification_status=(VerificationStatus.APPROVED if is_buyer else VerificationStatus.PENDING),
            )
        return user


class ProfileUpdateForm(forms.ModelForm):
    first_name = forms.CharField(
        label=_("Full / Display name"),
        max_length=80,
        widget=forms.TextInput(attrs={"class": "uu-input"}),
    )
    email = forms.EmailField(
        label=_("Email (optional)"),
        required=False,
        widget=forms.EmailInput(attrs={"class": "uu-input"}),
    )
    new_business_photo = forms.FileField(
        label=_("Update business photo (optional)"),
        required=False,
        widget=forms.ClearableFileInput(
            attrs={
                "class": "uu-input",
                "accept": "image/jpeg,image/png,image/webp",
                "data-photo-input": "profile_biz",
            }
        ),
    )
    new_business_photo_data_url = forms.CharField(
        required=False,
        widget=forms.HiddenInput(attrs={"data-photo-hidden": "profile_biz"}),
    )

    class Meta:
        model = UserProfile
        fields = ("business_name", "village_area", "contact_phone", "gstin")
        labels = {
            "business_name": _("Business / Farm name"),
            "village_area": _("Village or business location"),
            "contact_phone": _("Contact phone number"),
            "gstin": _("GSTIN"),
        }
        widgets = {
            "business_name": forms.TextInput(attrs={"class": "uu-input"}),
            "village_area": forms.TextInput(attrs={"class": "uu-input", "list": "uu-village-options"}),
            "contact_phone": forms.TextInput(attrs={"class": "uu-input"}),
            "gstin": forms.TextInput(attrs={"class": "uu-input", "placeholder": _("Optional GSTIN for B2B invoices")}),
        }

    def clean(self):
        cleaned = super().clean()
        up = cleaned.get("new_business_photo")
        data_url = cleaned.get("new_business_photo_data_url", "")
        cleaned["encoded_business_photo"] = encode_uploaded_photo(up, data_url) if (up or data_url) else ""
        return cleaned
