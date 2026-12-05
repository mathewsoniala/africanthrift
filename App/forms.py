from django import forms
from django.contrib.auth.forms import UserCreationForm

from .models import User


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