from django import forms
from django.contrib.auth import get_user_model
from django.contrib.auth.forms import UserCreationForm

from .models import Order
from .utils import normalize_kenyan_phone

User = get_user_model()


class SignUpForm(UserCreationForm):
    """Fields match signup.html exactly: first_name, last_name, username, email,
    password1, password2 and the terms checkbox. Nothing else is required, so the
    form can never fail on a field the page does not show."""

    terms = forms.BooleanField(
        required=True,
        error_messages={'required': "Please accept the Terms of Service and Privacy Policy."},
    )

    class Meta(UserCreationForm.Meta):
        model = User
        fields = ('first_name', 'last_name', 'username', 'email')

    def clean_email(self):
        email = self.cleaned_data['email'].strip().lower()
        if User.objects.filter(email__iexact=email).exists():
            raise forms.ValidationError("An account with this email already exists. Try signing in.")
        return email

    def save(self, commit=True):
        user = super().save(commit=False)
        user.email = self.cleaned_data['email']
        user.role = User.Role.CUSTOMER          # new sign-ups are always customers
        if commit:
            user.save()
        return user


class CheckoutForm(forms.ModelForm):
    class Meta:
        model = Order
        fields = ('full_name', 'email', 'phone', 'address', 'city', 'county', 'notes')
        widgets = {'notes': forms.Textarea(attrs={'rows': 2})}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for field in self.fields.values():
            field.widget.attrs['class'] = 'co-input'
        self.fields['phone'].widget.attrs.update({
            'placeholder': '0712 345 678',
            'inputmode': 'tel',
            'autocomplete': 'tel',
        })

    def clean_phone(self):
        phone = normalize_kenyan_phone(self.cleaned_data['phone'])
        if not phone:
            raise forms.ValidationError("Enter a valid M-Pesa number, e.g. 0712 345 678.")
        return phone


class _BootstrapForm(forms.Form):
    """Gives every input the Bootstrap look."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for field in self.fields.values():
            field.widget.attrs.setdefault('class', 'form-control')


class AddressForm(_BootstrapForm):
    """The customer's saved delivery address. Checkout pre-fills from these fields.
    (A plain Form, not a ModelForm, so a seller account without a business name
    can still save its address.)"""
    address = forms.CharField(max_length=255, label="Street address / building")
    city = forms.CharField(max_length=100, label="Town / city")
    county = forms.CharField(max_length=100, required=False)
    postal_code = forms.CharField(max_length=20, required=False)
    country = forms.CharField(max_length=100, initial='Kenya')

    def save(self, user):
        for name, value in self.cleaned_data.items():
            setattr(user, name, value.strip())
        user.save(update_fields=list(self.cleaned_data) + ['updated_at'])
        return user


class MpesaNumberForm(_BootstrapForm):
    """The M-Pesa number that checkout pre-fills."""
    phone = forms.CharField(
        max_length=20, label="M-Pesa number",
        widget=forms.TextInput(attrs={'placeholder': '0712 345 678', 'inputmode': 'tel'}))

    def clean_phone(self):
        phone = normalize_kenyan_phone(self.cleaned_data['phone'])
        if not phone:
            raise forms.ValidationError("Enter a valid M-Pesa number, e.g. 0712 345 678.")
        return phone