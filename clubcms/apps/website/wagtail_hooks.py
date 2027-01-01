"""
Wagtail hooks for the website app.

Registers the Maintenance admin page under Settings and
the Newsletter admin group in the sidebar.
"""

from django.db.models import Count, Q
from django.db.models.functions import TruncDate
from django.template.loader import render_to_string
from django.templatetags.static import static
from django.urls import path, reverse
from django.utils.html import format_html
from django.utils.translation import gettext_lazy as _

from wagtail import hooks
from wagtail.admin import messages
from wagtail.admin.menu import AdminOnlyMenuItem
from wagtail.admin.ui.components import Component
from wagtail.admin.viewsets.base import ViewSetGroup
from wagtail.permissions import policy_registry

from apps.core.theming.readability import club_warning
from apps.core.theming.resolver import for_settings
from apps.website.admin_contact import ContactMessageViewSet
from apps.website.admin_newsletter import (
    NewsletterCategoryViewSet,
    NewsletterSubscriptionViewSet,
    SentNewsletterViewSet,
)
from apps.website.functions import NEWSLETTER, FunctionMenuMixin, is_on
from apps.website.links import buttons_without_link
from apps.website.models import (
    ColorScheme,
    Footer,
    Navbar,
    NewsletterSubscription,
    PrivacyPage,
    SiteSettings,
)
from apps.website.versions import VERSIONED, is_used, version_that_stays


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


class NewsletterViewSetGroup(FunctionMenuMixin, ViewSetGroup):
    """Groups newsletter viewsets under a single sidebar item."""

    function = NEWSLETTER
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


class UnconfirmedAddressesPanel(Component):
    """
    Tells who manages the newsletter that old addresses are about to disappear.

    Only the ones from before the site asked for a confirmation: the others got an email.
    While the newsletter is off the days do not pass, so there is nothing to tell.
    """

    template_name = "admin/website/newsletter_unconfirmed.html"
    order = 60

    def get_context_data(self, parent_context):
        if not is_on(NEWSLETTER, parent_context["request"]):
            return {}
        user = parent_context["request"].user
        policy = policy_registry.get_by_type(NewsletterSubscription)
        if not policy.user_has_any_permission(user, ["view", "change", "delete"]):
            return {}
        days = (
            NewsletterSubscription.objects.filter(
                is_active=True, confirmed_at=None, confirm_by__isnull=False
            )
            .annotate(day=TruncDate("confirm_by"))
            .order_by("day")
            .values("day")
            .annotate(count=Count("pk"))
        )
        return {"days": days}


@hooks.register("construct_homepage_panels")
def add_unconfirmed_addresses(request, panels):
    panels.append(UnconfirmedAddressesPanel())


@hooks.register("register_admin_viewset")
def register_contact_message_viewset():
    return ContactMessageViewSet("contactmessage")


# ── Admin geocoder (address search and map for EventDetailPage) ───────────


@hooks.register("insert_global_admin_css")
def admin_geocoder_css():
    return format_html(
        '<link rel="stylesheet" href="{}">', static("css/admin_geocoder.css")
    )


@hooks.register("insert_global_admin_js")
def admin_geocoder_js():
    return render_to_string("admin/website/geocoder_scripts.html")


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


class PrivacyReminderPanel(Component):
    """What only the club can write for the privacy page, until it is there."""

    template_name = "admin/website/privacy_reminder.html"
    order = 52

    def get_context_data(self, parent_context):
        user = parent_context["request"].user
        pages = PrivacyPage.objects.live().select_related("locale")
        pages = [page for page in pages if page.permissions_for_user(user).can_edit()]
        sites = SiteSettings.get_permission_policy().sites_user_has_permission_for(user, "change")
        missing = [
            {
                "text": _("“%(title)s” (%(language)s) has no text of the club.")
                % {"title": page.title, "language": page.locale.get_display_name()},
                "url": reverse("wagtailadmin_pages:edit", args=[page.pk]),
                "link": _("Write it"),
            }
            for page in pages
            if not page.body
        ]
        for site in sites:
            missing += self._missing_on(site)
        return {"missing": missing}

    @staticmethod
    def _missing_on(site):
        club = SiteSettings.for_site(site)
        address = reverse("wagtailsettings:edit", args=["website", "sitesettings", site.pk])
        missing = []
        if not PrivacyPage.objects.live().exists():
            missing.append(
                {
                    "text": _("The site has no published privacy page, so the forms have no link to it."),
                    "url": reverse("wagtailadmin_explore", args=[site.root_page_id]),
                    "link": _("Add it under the home page"),
                }
            )
        if not club.site_name:
            missing.append(
                {"text": _("The name of the club is missing."), "url": address, "link": _("Write it")}
            )
        if not club.email:
            missing.append(
                {
                    "text": _("The email address that people can write to is missing."),
                    "url": address,
                    "link": _("Write it"),
                }
            )
        return missing


@hooks.register("construct_homepage_panels")
def add_privacy_reminder(request, panels):
    panels.append(PrivacyReminderPanel())


def _warn_about_colours(request, site_settings):
    warning = club_warning(for_settings(site_settings))
    if warning:
        messages.warning(request, warning)


def _warn_about_the_version(request, site_settings):
    """The colour scheme decides between light and dark, not the choice in the settings."""
    scheme, wanted = site_settings.color_scheme, site_settings.appearance
    if not scheme or wanted not in ("light", "dark"):
        return
    if scheme.is_dark_mode and wanted == "light":
        warning = _(
            "You chose “Light”, but the site stays dark, like the colour scheme “%(name)s”. "
            "To change it, choose a light colour scheme."
        )
    elif not scheme.is_dark_mode and wanted == "dark":
        warning = _(
            "You chose “Dark”, but the site stays light, like the colour scheme “%(name)s”. "
            "To change it, choose a dark colour scheme or none."
        )
    else:
        return
    messages.warning(request, warning % {"name": scheme.name})


@hooks.register("after_edit_setting")
def warn_about_the_colours_of_the_site(request, instance):
    if isinstance(instance, SiteSettings):
        _warn_about_the_version(request, instance)
        _warn_about_colours(request, instance)


@hooks.register("before_delete_snippet")
def say_what_takes_its_place(request, instances):
    """On the page that asks to confirm: see versions.py."""
    if request.method != "GET":
        return
    used = [row for row in instances if row._meta.label in VERSIONED and is_used(row)]
    leaving = [row.pk for row in instances]
    replaced = [row for row in used if version_that_stays(row, leaving)]
    if replaced:
        messages.info(
            request, _("Where it is used, its version in another language takes its place.")
        )
    if any(isinstance(row, (Navbar, Footer)) for row in used if row not in replaced):
        messages.warning(
            request,
            _(
                "The site uses it now. Until you choose another one in the site settings, "
                "the pages have none."
            ),
        )


@hooks.register("after_create_snippet")
@hooks.register("after_edit_snippet")
def warn_about_the_colours_of_a_scheme(request, instance):
    """With the sites that use it. If none does, as if all of them did."""
    if not isinstance(instance, ColorScheme):
        return
    sites = SiteSettings.objects.select_related("site")
    using = sites.filter(Q(color_scheme=instance) | Q(color_scheme_dark=instance))
    for site_settings in using or sites:
        if not using:
            site_settings.color_scheme = instance
        _warn_about_colours(request, site_settings)


@hooks.register("after_create_page")
@hooks.register("after_edit_page")
def say_which_buttons_have_no_link(request, page):
    # The automatic save shows no message: it would wait for another page
    if request.accepts("text/html") and (texts := buttons_without_link(page)):
        messages.warning(
            request,
            _(
                "Visitors do not see these buttons, because they have no link: %(texts)s. Choose "
                "a page or write an address for each one, or empty its text."
            )
            % {"texts": ", ".join(texts)},
        )
