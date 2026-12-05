from django import forms
from django.contrib.auth.forms import UserCreationForm
from .utils import normalize_kenyan_phone

from .models import *


class SignUpForm(UserCreationForm):
    role = forms.ChoiceField(
        choices=[(User.Role.CUSTOMER, 'Customer'), (User.Role.SELLER, 'Seller')],
        initial=User.Role.CUSTOMER,
    )

    class Meta:
        model = User
        fields = ('first_name', 'last_name', 'username', 'email', 'phone', 'role', 'business_name')

    def clean(self):
        cleaned = super().clean()
        if cleaned.get('role') == User.Role.SELLER and not cleaned.get('business_name'):
            self.add_error('business_name', 'Business name is required for sellers.')
        return cleaned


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