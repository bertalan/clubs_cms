"""
Wagtail hooks for the website app.

Registers the Maintenance admin page under Settings and
the Newsletter admin group in the sidebar.
"""

from django.templatetags.static import static
from django.urls import path, reverse
from django.utils.html import format_html
from django.utils.translation import gettext_lazy as _

from wagtail import hooks
from wagtail.admin import messages
from wagtail.admin.menu import AdminOnlyMenuItem
from wagtail.admin.ui.components import Component
from wagtail.admin.viewsets.base import ViewSetGroup

from apps.core.theming.readability import club_warning
from apps.core.theming.resolver import for_settings
from apps.website.admin_contact import ContactMessageViewSet
from apps.website.admin_newsletter import (
    NewsletterCategoryViewSet,
    NewsletterSubscriptionViewSet,
    SentNewsletterViewSet,
)
from apps.website.models import ColorScheme, SiteSettings


@hooks.register("register_admin_urls")
def register_maintenance_url():
    from apps.website.views_admin import MaintenanceView

    return [
        path("maintenance/", MaintenanceView.as_view(), name="maintenance_admin"),
    ]


@hooks.register("register_admin_urls")
def register_photo_preview_url():
    from apps.website.views import photo_upload_preview

    return [
        path(
            "photo-uploads/<int:pk>/preview/",
            photo_upload_preview,
            name="photo_upload_preview",
        ),
    ]


@hooks.register("after_publish_page")
def warn_about_the_missing_cover(request, page):
    """The cover image still waits after the page went live: it cannot be used."""
    from apps.website.models.uploads import PhotoUpload

    if page.live and PhotoUpload.objects.pending().filter(page=page.pk).exists():
        messages.warning(
            request,
            _(
                "The page was published without the cover image sent by its "
                "author: the file is missing, damaged or too large."
            ),
        )


@hooks.register("register_admin_urls")
def register_newsletter_admin_urls():
    from apps.website.views_admin import PreviewNewsletterView, SendNewsletterView

    return [
        path(
            "newsletter/send/<int:pk>/",
            SendNewsletterView.as_view(),
            name="newsletter_send",
        ),
        path(
            "newsletter/preview/<int:pk>/",
            PreviewNewsletterView.as_view(),
            name="newsletter_preview",
        ),
    ]


@hooks.register("register_settings_menu_item")
def register_maintenance_menu_item():
    return AdminOnlyMenuItem(
        _("Maintenance"),
        reverse("maintenance_admin"),
        icon_name="cog",
        order=9000,
    )


# ── Newsletter admin group ─────────────────────────────────────────────────


class NewsletterViewSetGroup(ViewSetGroup):
    """Groups newsletter viewsets under a single sidebar item."""

    menu_label = _("Newsletter")
    menu_icon = "mail"
    menu_order = 650
    items = (
        NewsletterCategoryViewSet,
        NewsletterSubscriptionViewSet,
        SentNewsletterViewSet,
    )


@hooks.register("register_admin_viewset")
def register_newsletter_viewset_group():
    return NewsletterViewSetGroup()


@hooks.register("register_admin_viewset")
def register_contact_message_viewset():
    return ContactMessageViewSet("contactmessage")


# ── Admin geocoder (Leaflet + Nominatim for EventDetailPage) ───────────────


LEAFLET_CSS = "https://unpkg.com/leaflet@1.9.4/dist/leaflet.css"
LEAFLET_JS = "https://unpkg.com/leaflet@1.9.4/dist/leaflet.js"


@hooks.register("insert_global_admin_css")
def admin_geocoder_css():
    return format_html(
        '<link rel="stylesheet" href="{leaflet}">'
        '<link rel="stylesheet" href="{geocoder}">',
        leaflet=LEAFLET_CSS,
        geocoder=static("css/admin_geocoder.css"),
    )


@hooks.register("insert_global_admin_js")
def admin_geocoder_js():
    return format_html(
        '<script src="{leaflet}"></script>'
        '<script src="{widget}"></script>'
        '<script src="{bridge}"></script>',
        leaflet=LEAFLET_JS,
        widget=static("js/geocoder-widget.js"),
        bridge=static("js/admin_geocoder.js"),
    )


# ── Theme ──────────────────────────────────────────────────────────────────


class ThemeProblemsPanel(Component):
    """Tells who can change it that a site does not show the theme it chose."""

    template_name = "admin/website/theme_problems.html"
    order = 50

    def get_context_data(self, parent_context):
        user = parent_context["request"].user
        sites = SiteSettings.get_permission_policy().sites_user_has_permission_for(
            user, "change"
        )
        problems = []
        for site_settings in SiteSettings.objects.filter(site__in=sites).select_related(
            "site", "color_scheme"
        ):
            active = for_settings(site_settings)
            if active.problem:
                problems.append(
                    {
                        "theme": site_settings.theme,
                        "site": site_settings.site,
                        "shown": active.label,
                        "url": reverse(
                            "wagtailsettings:edit",
                            args=["website", "sitesettings", site_settings.site_id],
                        ),
                    }
                )
        return {"problems": problems}


@hooks.register("construct_homepage_panels")
def add_theme_problems(request, panels):
    panels.append(ThemeProblemsPanel())


def _warn_about_colours(request, site_settings):
    warning = club_warning(site_settings, for_settings(site_settings))
    if warning:
        messages.warning(request, warning)


@hooks.register("after_edit_setting")
def warn_about_the_colours_of_the_site(request, instance):
    if isinstance(instance, SiteSettings):
        _warn_about_colours(request, instance)


@hooks.register("after_create_snippet")
@hooks.register("after_edit_snippet")
def warn_about_the_colours_of_a_scheme(request, instance):
    """With the sites that use it. If none does, as if all of them did."""
    if not isinstance(instance, ColorScheme):
        return
    sites = SiteSettings.objects.select_related("site")
    for site_settings in sites.filter(color_scheme=instance) or sites:
        site_settings.color_scheme = instance
        _warn_about_colours(request, site_settings)
