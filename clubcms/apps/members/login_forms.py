"""
Login forms outside the django-allauth views: Wagtail admin, Django admin and
Wagtail's login for private pages.

They keep checking the password as Django does, so accounts without a verified
email address still get in, and share the ``login_failed`` limit of the member
login.
"""

from allauth.account.adapter import get_adapter
from allauth.core.internal import ratelimit
from django.contrib.admin.forms import AdminAuthenticationForm
from django.contrib.auth.forms import AuthenticationForm
from wagtail.admin.forms.auth import LoginForm


class LimitedLoginMixin:
    """
    Refuse the login, even with the right password, after too many failures.

    Failures count per address, together with the member login, and per account
    from that address. A count per account alone would let a stranger who knows
    a staff username lock its owner out.
    """

    def clean(self):
        username = self.cleaned_data.get("username")
        if not username or not self.cleaned_data.get("password"):
            return super().clean()

        address = ratelimit.get_ip(self.request)
        # Counted before the check, so that parallel attempts cannot slip by.
        usage = ratelimit.consume(
            self.request,
            app="allauth.account",
            action="login_failed",
            key=f"login:{username.lower()}:{address}",
        )
        if usage is None:
            raise get_adapter().validation_error("too_many_login_attempts")
        cleaned_data = super().clean()
        usage.rollback()
        return cleaned_data


class WagtailAdminLoginForm(LimitedLoginMixin, LoginForm):
    pass


class DjangoAdminLoginForm(LimitedLoginMixin, AdminAuthenticationForm):
    pass


class PrivatePageLoginForm(LimitedLoginMixin, AuthenticationForm):
    pass
