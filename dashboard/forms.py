from django import forms
from django.contrib.auth.forms import AuthenticationForm
from django.contrib.auth.forms import PasswordResetForm

from App.models import Brand, Category, Product, StoreSettings


class AdminAuthenticationForm(AuthenticationForm):
    """Dashboard sign-in. Same checks as the customer form, plus: staff only.

    Customers who type their (correct) password here are told they have no
    dashboard access. This only happens after the password is verified, so it
    can't be used to discover which usernames exist."""

    remember_me = forms.BooleanField(required=False, label="Keep me signed in")

    error_messages = {
        **AuthenticationForm.error_messages,
        "invalid_login": "That username and password don't match. Check both and try again.",
        "not_staff": "This account doesn't have dashboard access. Ask an administrator to enable it.",
    }

    def __init__(self, request=None, *args, **kwargs):
        super().__init__(request, *args, **kwargs)
        self.fields["username"].label = "Username or email"
        self.fields["username"].widget.attrs.update({
            "autofocus": True,
            "autocomplete": "username",
            "placeholder": "you@company.com",
            "spellcheck": "false",
            "autocapitalize": "none",
        })
        self.fields["password"].widget.attrs.update({
            "autocomplete": "current-password",
            "placeholder": "Your password",
        })

    def confirm_login_allowed(self, user):
        super().confirm_login_allowed(user)
        if not user.is_staff:
            raise forms.ValidationError(self.error_messages["not_staff"], code="not_staff")


class ProductForm(forms.ModelForm):
    class Meta:
        model = Product
        fields = [
            "name", "brand", "category", "sizes",
            "price", "image", "description", "rating",
        ]
        widgets = {
            "name": forms.TextInput(attrs={"placeholder": "e.g. Bauer Vapor X3"}),
            "brand": forms.TextInput(attrs={"placeholder": "e.g. Bauer"}),
            "category": forms.TextInput(attrs={"placeholder": "e.g. Skates"}),
            "sizes": forms.TextInput(attrs={"placeholder": "e.g. 40,41,42"}),
            "description": forms.Textarea(attrs={"rows": 3}),
        }

    def clean_sizes(self):
        raw = self.cleaned_data.get("sizes", "")
        cleaned = ",".join(s.strip() for s in raw.split(",") if s.strip())
        if not cleaned:
            raise forms.ValidationError("Add at least one size, e.g. 40,41,42")
        return cleaned


class StoreSettingsForm(forms.ModelForm):
    class Meta:
        model = StoreSettings
        fields = [
            "store_name", "store_email", "store_phone", "currency_label",
            "delivery_fee", "commission_rate", "min_payout_amount",
        ]

    def clean_commission_rate(self):
        v = self.cleaned_data["commission_rate"]
        if v < 0 or v > 1:
            raise forms.ValidationError(
                "Enter a fraction between 0 and 1, e.g. 0.10 for 10%."
            )
        return v

    def clean_delivery_fee(self):
        v = self.cleaned_data["delivery_fee"]
        if v < 0:
            raise forms.ValidationError("Delivery fee cannot be negative.")
        return v


class BrandForm(forms.ModelForm):
    class Meta:
        model = Brand
        fields = ["name", "slug", "logo", "display_order", "is_active"]
        widgets = {
            "name": forms.TextInput(attrs={"placeholder": "e.g. Bauer"}),
            "slug": forms.TextInput(attrs={"placeholder": "auto-generated from name if left blank"}),
            "display_order": forms.NumberInput(attrs={"min": 0}),
        }

    def clean_name(self):
        name = (self.cleaned_data.get("name") or "").strip()
        if not name:
            raise forms.ValidationError("Brand name is required.")

        # Prevent duplicate brand names (case-insensitive)
        qs = Brand.objects.filter(name__iexact=name)
        if self.instance and self.instance.pk:
            qs = qs.exclude(pk=self.instance.pk)
        if qs.exists():
            raise forms.ValidationError(f"A brand named “{name}” already exists.")
        return name

    def clean_slug(self):
        slug = (self.cleaned_data.get("slug") or "").strip().lower()
        if not slug:
            # blank is fine — the model's save() will auto-generate a unique slug
            return ""

        qs = Brand.objects.filter(slug=slug)
        if self.instance and self.instance.pk:
            qs = qs.exclude(pk=self.instance.pk)
        if qs.exists():
            raise forms.ValidationError(
                f"Slug “{slug}” is already used by another brand."
            )
        return slug


class CategoryForm(forms.ModelForm):
    class Meta:
        model = Category
        fields = ["name", "slug", "image", "is_active", "sort_order"]
        widgets = {
            "name": forms.TextInput(attrs={"placeholder": "e.g. Skates"}),
            "slug": forms.TextInput(attrs={"placeholder": "auto-generated from name if left blank"}),
            "sort_order": forms.NumberInput(attrs={"min": 0}),
        }

    def clean_name(self):
        name = (self.cleaned_data.get("name") or "").strip()
        if not name:
            raise forms.ValidationError("Category name is required.")

        # Prevent duplicate category names (case-insensitive), include soft-deleted
        qs = Category.all_objects.filter(name__iexact=name)
        if self.instance and self.instance.pk:
            qs = qs.exclude(pk=self.instance.pk)
        if qs.exists():
            raise forms.ValidationError(f"A category named “{name}” already exists.")
        return name

    def clean_slug(self):
        slug = (self.cleaned_data.get("slug") or "").strip().lower()
        if not slug:
            # blank is fine — the model's save() will auto-generate a unique slug
            return ""

        qs = Category.all_objects.filter(slug=slug)
        if self.instance and self.instance.pk:
            qs = qs.exclude(pk=self.instance.pk)
        if qs.exists():
            raise forms.ValidationError(
                f"Slug “{slug}” is already used by another category."
            )
        return slug


class AdminPasswordResetForm(PasswordResetForm):
    """Same as Django's PasswordResetForm — just a named subclass for clarity.

    Django's default get_users already filters to is_active=True AND
    has_usable_password=True, which is what we want for admins.
    """
    pass