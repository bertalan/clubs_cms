"""
What every sign-up asks: ``ACCOUNT_SIGNUP_FORM_CLASS``.

allauth builds all its sign-up forms on this one: the form of the page, the one after the
login with a social account, the one with a passkey. It must not import
``allauth.account.forms``, which imports it.
"""

from django import forms
from django.utils import timezone
from django.utils.translation import gettext_lazy as _


class AdultDeclarationForm(forms.Form):
    """The site is for adults only: who signs up says so, and the site keeps the day."""

    is_adult = forms.BooleanField(
        label=_("I am at least 18 years old"),
        error_messages={
            "required": _("To sign up you must be at least 18 years old and tick this box."),
        },
    )

    def signup(self, request, user):
        """Called by allauth after it has saved the new user."""
        user.adult_declared_on = timezone.localdate()
        user.save(update_fields=["adult_declared_on"])
