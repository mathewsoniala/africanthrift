from django import forms
from django.contrib.auth.forms import AuthenticationForm
from django.contrib.auth.forms import PasswordResetForm


from App.models import Brand, Category, Product, StoreSettings, Offer


class AdminAuthenticationForm(AuthenticationForm):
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

        qs = Brand.objects.filter(name__iexact=name)
        if self.instance and self.instance.pk:
            qs = qs.exclude(pk=self.instance.pk)
        if qs.exists():
            raise forms.ValidationError(f"A brand named “{name}” already exists.")
        return name

    def clean_slug(self):
        slug = (self.cleaned_data.get("slug") or "").strip().lower()
        if not slug:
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

        qs = Category.all_objects.filter(name__iexact=name)
        if self.instance and self.instance.pk:
            qs = qs.exclude(pk=self.instance.pk)
        if qs.exists():
            raise forms.ValidationError(f"A category named “{name}” already exists.")
        return name

    def clean_slug(self):
        slug = (self.cleaned_data.get("slug") or "").strip().lower()
        if not slug:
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
    pass


class OfferForm(forms.ModelForm):
    class Meta:
        model = Offer
        fields = ["product", "discount_percent", "starts_at", "ends_at"]
        widgets = {
            "starts_at": forms.DateTimeInput(
                attrs={"type": "datetime-local"}, format="%Y-%m-%dT%H:%M"),
            "ends_at": forms.DateTimeInput(
                attrs={"type": "datetime-local"}, format="%Y-%m-%dT%H:%M"),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        # Exclude any product that already has an ACTIVE offer (live, scheduled, or
        # paused-but-active). This matches Offer.clean()'s overlap check.
        busy = Offer.objects.filter(is_active=True).values_list("product_id", flat=True)
        self.fields["product"].queryset = (
            Product.objects.exclude(pk__in=busy).order_by("name"))
        self.fields["starts_at"].input_formats = ["%Y-%m-%dT%H:%M"]
        self.fields["ends_at"].input_formats = ["%Y-%m-%dT%H:%M"]
        self.fields["ends_at"].required = False

    def clean(self):
        cleaned = super().clean()
        # Run the model's overlap validation against the cleaned values.
        if cleaned and cleaned.get("product"):
            offer = Offer(
                product=cleaned["product"],
                discount_percent=cleaned.get("discount_percent"),
                starts_at=cleaned.get("starts_at"),
                ends_at=cleaned.get("ends_at"),
            )
            try:
                offer.clean()
            except forms.ValidationError as e:
                raise e
        return cleaned