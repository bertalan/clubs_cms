"""Admin pages of the core app."""

from django import forms
from django.conf import settings
from django.core.exceptions import PermissionDenied
from django.http import Http404
from django.urls import reverse_lazy
from django.utils.text import capfirst
from django.utils.translation import gettext_lazy as _
from django.views.generic import FormView

from wagtail.admin import messages
from wagtail.admin.views.generic.base import WagtailAdminTemplateMixin
from wagtail.models import Site

from apps.core.demo import reload
from apps.core.demo.loader import DemoLoader
from apps.website.models import SiteSettings


class ReloadDemoForm(forms.Form):
    """The name of the site, typed by hand: nobody deletes a site with one click."""

    site_name = forms.CharField(
        label=_("Name of the site"),
        widget=forms.TextInput(attrs={"autocomplete": "off"}),
    )

    def __init__(self, *args, expected, **kwargs):
        super().__init__(*args, **kwargs)
        self.expected = expected
        self.fields["site_name"].help_text = _("To confirm, type: %(name)s") % {
            "name": expected
        }

    def clean_site_name(self):
        def simple(name):
            return " ".join(name.split()).casefold()

        value = self.cleaned_data["site_name"]
        if simple(value) != simple(self.expected):
            raise forms.ValidationError(
                _("This is not the name of the site. Type: %(name)s"),
                params={"name": self.expected},
            )
        return value


class ReloadDemoView(WagtailAdminTemplateMixin, FormView):
    """Asks for a confirmation, starts the reload and shows how it goes."""

    template_name = "core/admin/reload_demo.html"
    page_title = _("Reload the demo data")
    header_icon = "rotate"
    form_class = ReloadDemoForm
    success_url = reverse_lazy("reload_demo")

    def dispatch(self, request, *args, **kwargs):
        if not settings.DEMO_SITE:
            raise Http404
        if not request.user.is_superuser:
            raise PermissionDenied
        return super().dispatch(request, *args, **kwargs)

    def get_breadcrumbs_items(self):
        return [*self.breadcrumbs_items, {"url": "", "label": self.page_title}]

    def get_form_kwargs(self):
        site = Site.objects.filter(is_default_site=True).first()
        name = SiteSettings.for_site(site).resolved_site_name if site else ""
        return {**super().get_form_kwargs(), "expected": name or settings.WAGTAIL_SITE_NAME}

    def form_valid(self, form):
        try:
            reload.start(self.request.user)
        except reload.AlreadyRunning:
            messages.error(self.request, _("A reload is already waiting or running."))
        return super().form_valid(form)

    def form_invalid(self, form):
        form.fields["site_name"].widget.attrs["autofocus"] = True
        return super().form_invalid(form)

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        status = reload.last_reload()
        context["status"] = status
        if not status or not status.is_active:
            context["rows"] = sorted(
                (str(capfirst(model._meta.verbose_name_plural)), count)
                for model, count in DemoLoader.rows_to_delete(primary=True).items()
            )
        return context
