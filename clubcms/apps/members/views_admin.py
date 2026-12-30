"""Admin page to reset the two-step verification of another person."""

from django.contrib import messages
from django.core.exceptions import PermissionDenied
from django.shortcuts import get_object_or_404, redirect
from django.utils.translation import gettext as _
from django.utils.translation import gettext_lazy
from django.views.generic import TemplateView
from wagtail.admin.views.generic.base import WagtailAdminTemplateMixin

from apps.members import two_step
from apps.members.models import ClubUser


class ResetTwoStepView(WagtailAdminTemplateMixin, TemplateView):
    template_name = "admin/members/two_step_reset.html"
    page_title = gettext_lazy("Reset two-step verification")
    header_icon = "lock"

    def dispatch(self, request, *args, **kwargs):
        if not request.user.is_superuser:
            raise PermissionDenied
        self.person = get_object_or_404(ClubUser, pk=kwargs["user_id"])
        if self.person == request.user:
            # There the site asks for the password, or for the second step.
            return redirect("mfa_index")
        return super().dispatch(request, *args, **kwargs)

    def get_breadcrumbs_items(self):
        return [*self.breadcrumbs_items, {"url": "", "label": self.page_title}]

    def get_context_data(self, **kwargs):
        return {**super().get_context_data(**kwargs), "person": self.person}

    def post(self, request, *args, **kwargs):
        name = {"name": self.person.username}
        if two_step.reset(self.person, by=request.user):
            messages.success(
                request,
                _("Two-step verification of %(name)s was reset. The person gets an email.") % name,
            )
        else:
            messages.warning(
                request,
                _("Two-step verification of %(name)s was reset, but the email could not be sent: tell the person yourself.") % name,
            )
        return redirect("clubusers:edit", self.person.pk)
