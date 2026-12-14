from django import forms
from django.contrib.auth.forms import AuthenticationForm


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
        super().confirm_login_allowed(user)          # blocks inactive / soft-deleted users
        # User.save() sets is_staff for role='admin', so is_staff is the one test.
        if not user.is_staff:
            raise forms.ValidationError(self.error_messages["not_staff"], code="not_staff")
