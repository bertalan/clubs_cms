"""
Wagtail's password views, with the limits that Wagtail does not have.

They replace the original views in clubcms/urls.py, at the same URLs.
"""

import unicodedata

from allauth.account.adapter import get_adapter
from allauth.core.internal import ratelimit
from wagtail.admin.views.account import PasswordResetView


class AdminPasswordResetView(PasswordResetView):
    """
    Password reset of the Wagtail admin, on the ``reset_password`` limit that
    django-allauth applies to the member page: per visitor and per target.
    """

    def form_valid(self, form):
        # Same folding as Django's PasswordResetForm: another spelling that
        # finds the same account must not start a new count.
        email = unicodedata.normalize("NFKC", form.cleaned_data["email"]).casefold()
        # Counted before looking for the account, so the answer does not tell
        # whether there is one.
        if not ratelimit.consume(
            self.request, app="allauth.account", action="reset_password", key=email
        ):
            form.add_error(None, get_adapter().validation_error("rate_limited"))
            return self.form_invalid(form)
        return super().form_valid(form)
