"""The admin page of the themes: see them, try them, turn them on or off, choose one."""

from django.conf import settings as django_settings
from django.db import transaction
from django.http import HttpResponseRedirect
from django.shortcuts import get_object_or_404, redirect
from django.utils.decorators import method_decorator
from django.utils.http import url_has_allowed_host_and_scheme
from django.utils.translation import get_language, gettext_lazy
from django.utils.translation import gettext as _
from django.views.decorators.http import require_POST
from django.views.generic import TemplateView

from wagtail.admin import messages
from wagtail.admin.auth import permission_required
from wagtail.admin.views.generic.base import WagtailAdminTemplateMixin
from wagtail.log_actions import log
from wagtail.models import Site

from apps.core.theming import readability
from apps.core.theming.models import PERMISSION, Theme, theme_choices
from apps.core.theming.resolver import TRIAL_KEY, for_settings
from apps.website.models import SiteSettings

INDEX = "themes_admin"


def _all_settings():
    """The settings of every site. A site without settings gets them, as in the pages."""
    return [SiteSettings.for_site(site) for site in Site.objects.all()]


def _names(settings):
    return ", ".join(str(each.site) for each in settings)


def _home():
    """In the language of this person in the admin, which can be one that the site has not."""
    language = get_language()
    return f"/{language}/" if language in dict(django_settings.LANGUAGES) else "/"


def _back(request, otherwise):
    """To the page where the person was, when it is a page of this site."""
    address = request.POST.get("next", "")
    # "#top" or "page/" would count from this address, which only takes a POST.
    is_whole = address.startswith(("/", "http://", "https://"))
    if is_whole and url_has_allowed_host_and_scheme(
        address, allowed_hosts={request.get_host()}, require_https=request.is_secure()
    ):
        return HttpResponseRedirect(address)
    return redirect(otherwise)


@method_decorator(permission_required(PERMISSION), name="dispatch")
class ThemesView(WagtailAdminTemplateMixin, TemplateView):
    template_name = "core/admin/themes.html"
    page_title = gettext_lazy("Themes")
    header_icon = "view"

    def get_breadcrumbs_items(self):
        return [*self.breadcrumbs_items, {"url": "", "label": self.page_title}]

    def get_context_data(self, **kwargs):
        sites, users = [], {}
        for settings in _all_settings():
            users.setdefault(settings.theme, []).append(settings)
            active = for_settings(settings)
            sites.append(
                {
                    "site": settings.site,
                    "theme": settings.theme,
                    "choices": theme_choices(settings.theme),
                    "problem": active.problem,
                    "shown": active.label,
                    "weak": readability.by_scheme(active),
                }
            )
        cards = [
            {"theme": theme, "users": _names(users.get(theme.slug, []))}
            for theme in Theme.objects.all()
        ]
        for card in cards:
            theme = card["theme"].definition
            if theme:
                card["pictures"] = [theme.values(mode) for mode in theme.modes]
                card["weak"] = readability.of_theme(theme)
        return super().get_context_data(sites=sites, cards=cards, **kwargs)


@require_POST
@permission_required(PERMISSION)
def try_theme(request, slug):
    theme = get_object_or_404(Theme, slug=slug)
    if not theme.is_usable:
        messages.error(request, theme.problem)
        return redirect(INDEX)
    request.session[TRIAL_KEY] = slug
    return _back(request, _home())


@require_POST
@permission_required(PERMISSION)
def stop_trial(request):
    request.session.pop(TRIAL_KEY, None)
    return _back(request, INDEX)


@require_POST
@permission_required(PERMISSION)
def switch_theme(request, slug):
    on = bool(request.POST.get("on"))
    with transaction.atomic():
        # Locked: nobody can choose it for a site in the meantime.
        theme = get_object_or_404(Theme.objects.select_for_update(), slug=slug)
        users = _names(each for each in _all_settings() if each.theme == slug)
        if on and not theme.is_usable:
            messages.error(request, theme.problem)
        elif users and not on:
            messages.error(
                request,
                _(
                    "“%(theme)s” is the theme of %(sites)s: choose another theme "
                    "there, then switch it off."
                )
                % {"theme": theme, "sites": users},
            )
        else:
            theme.is_enabled = on
            theme.save(update_fields=["is_enabled"])
            log(instance=theme, action="wagtail.edit", user=request.user)
            done = _("“%(theme)s” is on.") if on else _("“%(theme)s” is off.")
            messages.success(request, done % {"theme": theme})
    return redirect(INDEX)


@require_POST
@permission_required(PERMISSION)
def choose_theme(request, site_id):
    settings = SiteSettings.for_site(get_object_or_404(Site, pk=site_id))
    with transaction.atomic():
        theme = (
            Theme.objects.select_for_update()
            .filter(slug=request.POST.get("theme", ""), is_enabled=True)
            .first()
        )
        if theme is None or not theme.is_usable:
            messages.error(request, _("Choose one of the themes that are on."))
            return redirect(INDEX)
        settings.theme = theme.slug
        settings.save(update_fields=["theme"])
        log(instance=settings, action="wagtail.edit", user=request.user)
    # So that the person sees what everybody sees.
    request.session.pop(TRIAL_KEY, None)
    messages.success(
        request,
        _("%(site)s now uses the theme “%(theme)s”.")
        % {"site": settings.site, "theme": theme},
    )
    return redirect(INDEX)
