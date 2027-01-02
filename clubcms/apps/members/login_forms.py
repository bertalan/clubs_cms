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

    Failures count together with those of the member login: per address, and per
    account from that address (see ``AccountAdapter``).
    """

    def clean(self):
        username = self.cleaned_data.get("username")
        if not username or not self.cleaned_data.get("password"):
            return super().clean()

        adapter = get_adapter()
        # Counted before the check, so that parallel attempts cannot slip by.
        usage = ratelimit.consume(
            self.request,
            app="allauth.account",
            action="login_failed",
            key=adapter._get_login_attempts_cache_key(self.request, username=username),
        )
        if usage is None:
            raise adapter.validation_error("too_many_login_attempts")
        cleaned_data = super().clean()
        usage.rollback()
        return cleaned_data


class WagtailAdminLoginForm(LimitedLoginMixin, LoginForm):
    pass


class DjangoAdminLoginForm(LimitedLoginMixin, AdminAuthenticationForm):
    def confirm_login_allowed(self, user):
        """Also an administrator without ``is_staff``, which the panel does not set."""
        if not (user.is_active and user.is_superuser):
            super().confirm_login_allowed(user)


class PrivatePageLoginForm(LimitedLoginMixin, AuthenticationForm):
    pass
