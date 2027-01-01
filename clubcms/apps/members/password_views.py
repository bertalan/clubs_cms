"""
Wagtail's password views, with the limits that Wagtail does not have.

They replace the original views in clubcms/urls.py, at the same URLs.
"""

import unicodedata
from functools import wraps

from allauth.account.adapter import get_adapter
from allauth.core.internal import ratelimit
from wagtail import views as wagtail_views
from wagtail.admin.views.account import PasswordResetView
from wagtail.documents.views import serve as document_views

from apps.members.password_reset import StaffResetForm


class AdminPasswordResetView(PasswordResetView):
    """
    Password reset of the Wagtail admin, on the ``reset_password`` limit that
    django-allauth applies to the member page: per visitor and per target.
    """

    def get_form_class(self):
        return StaffResetForm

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


def _limit_shared_password(view, kind):
    """
    Limit the wrong passwords sent to a Wagtail ``authenticate_with_password``.

    They count on the ``login_failed`` limit: per address, together with the
    logins, and per restriction from that address. A count per restriction alone
    would let a stranger close the page to everybody.
    """

    @wraps(view)
    def limited(request, restriction_id, **kwargs):
        if request.method != "POST":
            return view(request, restriction_id, **kwargs)

        address = ratelimit.get_ip(request)
        usage = ratelimit.consume(
            request,
            app="allauth.account",
            action="login_failed",
            key=f"{kind}:{restriction_id}:{address}",
        )
        if usage is None:
            # Without a password the view can only show its form again.
            request.POST = request.POST.copy()
            request.POST.pop("password", None)
            response = view(request, restriction_id, **kwargs)
            error = get_adapter().validation_error("too_many_login_attempts")
            form = response.context_data["form"]
            form.errors["password"] = form.error_class(error.messages)
            return response

        response = view(request, restriction_id, **kwargs)
        if response.status_code == 302:
            usage.rollback()
        return response

    return limited


page_password = _limit_shared_password(
    wagtail_views.authenticate_with_password, "page"
)
document_password = _limit_shared_password(
    document_views.authenticate_with_password, "collection"
)
