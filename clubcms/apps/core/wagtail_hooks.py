"""
Wagtail hooks for core functionality.

Register admin ViewSets for transactional models (Activity, Comment, Reaction).
Inject global admin CSS/JS for field help tooltips.
"""

import os

from django.conf import settings
from django.contrib.auth.models import Permission
from django.templatetags.static import static
from django.urls import path, reverse
from django.utils.html import format_html, format_html_join
from django.utils.translation import gettext, pgettext
from django.utils.translation import gettext_lazy as _

from wagtail import hooks
from wagtail.admin.menu import AdminOnlyMenuItem, MenuItem
from wagtail.admin.ui.components import Component
from wagtail.log_actions import LogFormatter

from apps.core.admin import activity_viewset, comment_viewset, reaction_viewset
from apps.core.animations import AnimationOperation
from apps.core.privacy_dialog import page_viewset
from apps.core.sections import join_other_languages
from apps.core.theming.models import PERMISSION as MANAGE_THEMES
from apps.core.vulnerabilities import open_vulnerabilities


@hooks.register("register_icons")
def register_custom_icons(icons):
    icons.append("wagtailadmin/icons/bolt.svg")
    return icons


@hooks.register("register_image_operations")
def register_animation():
    return [("animation", AnimationOperation)]


@hooks.register("register_admin_viewset", order=1)  # after the one of Wagtail
def register_page_viewset():
    return page_viewset


@hooks.register("register_admin_viewset")
def register_comment_viewset():
    return comment_viewset


@hooks.register("register_admin_viewset")
def register_activity_viewset():
    return activity_viewset


@hooks.register("register_admin_viewset")
def register_reaction_viewset():
    return reaction_viewset


@hooks.register("insert_global_admin_css")
def admin_guide_css():
    return format_html(
        '<link rel="stylesheet" href="{}">',
        static("css/admin_guide.css"),
    )


@hooks.register("insert_global_admin_css")
def admin_messages_css():
    return format_html(
        '<link rel="stylesheet" href="{}">',
        static("css/admin_messages.css"),
    )


@hooks.register("insert_global_admin_css")
def admin_colorpicker_css():
    return format_html(
        '<link rel="stylesheet" href="{}">',
        static("css/admin_colorpicker.css"),
    )


@hooks.register("insert_global_admin_js")
def admin_guide_js():
    return format_html(
        '<script src="{}"></script>',
        static("js/admin_guide.js"),
    )


@hooks.register("insert_global_admin_js")
def admin_colorpicker_js():
    return format_html(
        '<script src="{}" data-msg-label="{}"></script>',
        static("js/admin_colorpicker.js"),
        gettext("Colour picker"),
    )


@hooks.register("after_create_page")
def join_the_same_section(request, page):
    join_other_languages(page)


# ── Known vulnerabilities of the libraries ─────────────────────────────────


class LibraryVulnerabilitiesPanel(Component):
    """What the weekly check found, for the administrators only."""

    template_name = "admin/core/library_vulnerabilities.html"
    order = 40

    def get_context_data(self, parent_context):
        user = parent_context["request"].user
        return {"found": open_vulnerabilities() if user.is_superuser else []}


@hooks.register("construct_homepage_panels")
def add_library_vulnerabilities(request, panels):
    panels.append(LibraryVulnerabilitiesPanel())


# ── Themes ─────────────────────────────────────────────────────────────────


class WaitingPanel(Component):
    """What the members have sent and waits for an answer, for those who can give it."""

    template_name = "admin/core/waiting.html"
    order = 31  # after the payments, see apps.events

    def get_context_data(self, parent_context):
        from apps.core.views_contributions import waiting_contributions
        from apps.members.models import MembershipRequest
        from apps.website.models import GalleryPage, PhotoUpload
        from apps.website.models.uploads import is_photo_moderator

        user = parent_context["request"].user
        context = {"contributions": waiting_contributions(user).count()}
        if user.has_perm("members.change_membershiprequest"):
            context["requests"] = MembershipRequest.objects.filter(status="pending").count()
        for gallery in GalleryPage.objects.live() if is_photo_moderator(user) else ():
            gallery = gallery.localized
            if gallery.url:  # a page outside of every site has none
                # A cover waits with its page, which is one of the contributions
                context["photos"] = PhotoUpload.objects.pending().filter(page=None).count()
                context["photos_url"] = gallery.url + gallery.reverse_subpage("moderation_queue")
                break
        return context


@hooks.register("construct_homepage_panels")
def add_waiting(request, panels):
    panels.append(WaitingPanel())


@hooks.register("register_admin_urls")
def register_contributions_urls():
    from apps.core.views_contributions import WaitingContributionsView as view

    return [
        path("contributions/", view.as_view(), name="waiting_contributions"),
        path(
            "contributions/results/",
            view.as_view(results_only=True),
            name="waiting_contributions_results",
        ),
    ]


@hooks.register("register_log_actions")
def register_contributions_log(actions):
    from apps.core.models import SENT_FROM_SITE

    actions.register_action(SENT_FROM_SITE, _("Sent from the site"), _("Sent from the site"))


@hooks.register("register_admin_urls")
def register_themes_urls():
    from apps.core import views_themes as views

    return [
        path("themes/", views.ThemesView.as_view(), name="themes_admin"),
        path("themes/stop/", views.stop_trial, name="themes_stop"),
        path("themes/site/<int:site_id>/", views.choose_theme, name="themes_choose"),
        path("themes/theme/<slug:slug>/try/", views.try_theme, name="themes_try"),
        path("themes/theme/<slug:slug>/switch/", views.switch_theme, name="themes_switch"),
    ]


class ThemesMenuItem(MenuItem):
    def is_shown(self, request):
        return request.user.has_perm(MANAGE_THEMES)


@hooks.register("register_settings_menu_item")
def register_themes_menu_item():
    return ThemesMenuItem(
        _("Themes"), reverse("themes_admin"), name="themes", icon_name="view", order=750
    )


@hooks.register("register_permissions")
def register_themes_permission():
    """So that a group can have it."""
    return Permission.objects.filter(
        content_type__app_label="core", codename="manage_themes"
    )


# ── Reload of the demo data ───────────────────────────────────────────────


@hooks.register("register_admin_urls")
def register_reload_demo_url():
    from apps.core.views_admin import ReloadDemoView

    # Always there: the view reads DEMO_SITE at each request.
    return [path("reload-demo/", ReloadDemoView.as_view(), name="reload_demo")]


# Before the hook of Wagtail, which has another view at the same address.
@hooks.register("register_admin_urls", order=-1)
def register_add_images_url():
    from apps.core.views_images import AddImagesView

    return [path("images/multiple/add/", AddImagesView.as_view(), name="add_images")]


class DemoPanel(Component):
    """How the reloads of a demo site go. On the site of a club it is empty."""

    template_name = "core/admin/demo_panel.html"
    order = 30

    def get_context_data(self, parent_context):
        from apps.core.demo import automatic, reload, uploads

        if not settings.DEMO_SITE:
            return {}
        last = reload.last_reload()
        return {
            "automatic": automatic.overview(),
            **automatic.countdown(),
            "has_contact": bool(settings.DEMO_CONTACT),
            "problem": last and last.problem,
            "files_left": last and last.data.get("files_left"),
            "used_mb": uploads.used() / uploads.MB,
            "total_mb": settings.DEMO_UPLOAD_TOTAL_MB,
            "is_superuser": parent_context["request"].user.is_superuser,
        }


@hooks.register("construct_homepage_panels")
def add_demo_panel(request, panels):
    panels.append(DemoPanel())


class ReloadDemoMenuItem(AdminOnlyMenuItem):
    def is_shown(self, request):
        return settings.DEMO_SITE and super().is_shown(request)


@hooks.register("register_settings_menu_item")
def register_reload_demo_menu_item():
    return ReloadDemoMenuItem(
        _("Reload the demo data"),
        reverse("reload_demo"),
        name="reload-demo",
        icon_name="rotate",
        order=9010,
    )


@hooks.register("register_log_actions")
def register_reload_demo_log(actions):
    from apps.core.demo import reload

    @actions.register_action(reload.ACTION)
    class ReloadDemoFormatter(LogFormatter):
        label = _("Reload the demo data")

        def format_message(self, log_entry):
            return reload.State(log_entry.data["state"]).label


# ── Backups ───────────────────────────────────────────────────────────────


class BackupProblemsPanel(Component):
    """On the home page only while something is wrong, for the administrators only."""

    template_name = "admin/core/backup_problems.html"
    order = 45

    def get_context_data(self, parent_context):
        if not parent_context["request"].user.is_superuser:
            return {}
        from apps.core.backups import alerts, installation
        from apps.core.backups.models import BackupSettings
        from apps.core.backups.problems import Problem

        settings = BackupSettings.load()
        return {
            "failing_since": settings.failing_since,
            "is_overdue": alerts.is_overdue(settings),
            "is_paused": installation.is_paused(),
            "out_of_reach": installation.is_out_of_reach() and Problem.OWNER.label,
        }


@hooks.register("construct_homepage_panels")
def add_backup_problems(request, panels):
    panels.append(BackupProblemsPanel())


@hooks.register("register_admin_urls")
def register_backups_urls():
    from apps.core import views_backups as views

    return [
        path("backups/", views.BackupsView.as_view(), name="backups"),
        path("backups/start/", views.StartBackupView.as_view(), name="backups_start"),
        path("backups/real-site/", views.EndPauseView.as_view(), name="backups_end_pause"),
        path(
            "backups/old/<str:name>/delete/", views.DeleteFormerView.as_view(),
            name="backups_delete_former",
        ),
        path("backups/key/", views.NewKeyView.as_view(), name="backups_new_key"),
        path("backups/key/confirm/", views.ConfirmKeyView.as_view(), name="backups_confirm_key"),
    ]


@hooks.register("register_settings_menu_item")
def register_backups_menu_item():
    return AdminOnlyMenuItem(
        _("Backups"), reverse("backups"), name="backups", icon_name="download", order=9000
    )


@hooks.register("register_log_actions")
def register_backups_log(actions):
    actions.register_action(
        "backups.recovery_key", _("Change the recovery key"), _("New recovery key of the backups")
    )
    actions.register_action(
        "backups.end_pause", _("Start the backups again after a restore"),
        _("The backups can start again after a restore"),
    )
    actions.register_action(
        "backups.delete_former", _("Delete old backups on the server"),
        _("Old backups on the server deleted"),
    )


# ── Icon picker (Font Awesome 6) ──────────────────────────────────────────

@hooks.register("insert_global_admin_css")
def admin_iconpicker_css():
    return format_html(
        '<link rel="stylesheet" href="{fa}"><link rel="stylesheet" href="{picker}">',
        fa=static("vendor/fontawesome/css/all.min.css"),
        picker=static("css/admin_iconpicker.css"),
    )


@hooks.register("insert_global_admin_js")
def admin_iconpicker_js():
    texts = {
        "choose": gettext("Choose icon"),
        "clear": gettext("Clear icon"),
        "search": gettext("Search icons…"),
        "empty": gettext("No icons found"),
        "transport": gettext("Transport"),
        "events": gettext("Events"),
        "people": gettext("People"),
        "social": gettext("Social"),
        "location": gettext("Location"),
        "food": gettext("Food & Drink"),
        "aid": gettext("Aid & Medical"),
        "tools": gettext("Tools"),
        "media": gettext("Media"),
        "commerce": gettext("Commerce"),
        "weather": gettext("Weather"),
        "objects": gettext("Objects"),
        "outlined": pgettext("icons", "Outlined"),
    }
    return format_html(
        '<script src="{}"{}></script>',
        static("js/admin_iconpicker.js"),
        format_html_join("", ' data-msg-{}="{}"', texts.items()),
    )
