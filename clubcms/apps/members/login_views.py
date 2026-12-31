"""
The logins outside the django-allauth pages: Wagtail admin, Django admin and Wagtail's
login for private pages. They replace the original views in clubcms/urls.py.

After the password they continue with the login steps of allauth, so nobody has a session
before the second step.
"""

from allauth.account.app_settings import EmailVerificationMethod
from allauth.account.internal.flows.login import record_authentication
from allauth.account.utils import perform_login
from django.contrib import admin
from django.contrib.auth import logout
from django.contrib.auth.views import LoginView
from django.shortcuts import redirect
from django.urls import reverse_lazy
from django.utils.translation import gettext as _
from wagtail.admin.views.account import LoginView as WagtailLoginView

from apps.members.login_forms import DjangoAdminLoginForm, PrivatePageLoginForm


class StepsLoginView(LoginView):
    def form_valid(self, form):
        if self.request.user.is_authenticated:
            # The pages of the second step send away who is already logged in.
            logout(self.request)
        user = form.get_user()
        record_authentication(self.request, user, "password")
        return perform_login(
            self.request,
            user,
            # As before allauth: these logins accept an address never confirmed.
            email_verification=EmailVerificationMethod.NONE,
            redirect_url=self.get_success_url(),
        )


class AdminLoginView(WagtailLoginView, StepsLoginView):
    """Wagtail's view, which then sets how long the session lasts."""


class PrivatePageLoginView(StepsLoginView):
    template_name = "wagtailcore/login.html"
    authentication_form = PrivatePageLoginForm


class DjangoAdminLoginView(StepsLoginView):
    """As in AdminSite.login()."""

    template_name = "admin/login.html"
    authentication_form = DjangoAdminLoginForm
    next_page = reverse_lazy("admin:index")

    def get(self, request, *args, **kwargs):
        if admin.site.has_permission(request):
            return redirect(self.get_success_url())
        return super().get(request, *args, **kwargs)

    def get_context_data(self, **kwargs):
        return {
            **super().get_context_data(**kwargs),
            **admin.site.each_context(self.request),
            "title": _("Log in"),
            "subtitle": None,
            "app_path": self.request.get_full_path(),
            "username": self.request.user.get_username(),
            self.redirect_field_name: self.get_success_url(),
        }
