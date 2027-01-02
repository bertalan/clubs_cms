"""
The Django admin, at /django-admin/: only for administrators.

Its forms are the plain ones of the models, without the checks of the panel, where the staff
work. So there is one rule for the whole site, also for a model that a library adds.
"""

from functools import wraps

from django.contrib.admin import AdminSite
from django.contrib.admin.apps import AdminConfig
from django.urls import reverse
from django.utils.translation import gettext as _

from apps.core.exceptions import AccessDenied


class AdministratorsConfig(AdminConfig):
    default_site = "apps.members.django_admin.AdministratorsSite"


class AdministratorsSite(AdminSite):
    def has_permission(self, request):
        return request.user.is_active and request.user.is_superuser

    def admin_view(self, view, cacheable=False):
        page = super().admin_view(view, cacheable)

        @wraps(page)
        def refuse_or_open(request, *args, **kwargs):
            # Django sends to its login also who is logged in already, without a reason.
            if request.user.is_authenticated and not self.has_permission(request):
                raise _only_administrators(request.user)
            return page(request, *args, **kwargs)

        return refuse_or_open


def _only_administrators(user):
    from apps.members.access import Refusal  # needs the models, which are not ready above

    text = _("Only administrators can open this page.")
    if not user.has_perm("wagtailadmin.access_admin"):
        return AccessDenied(text)
    panel = {"admin_url": reverse("wagtailadmin_home"), "admin_label": _("Go to the admin")}
    return AccessDenied(text, refusal=Refusal(text, (), **panel))
