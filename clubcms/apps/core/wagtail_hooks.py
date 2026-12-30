"""
Wagtail hooks for core functionality.

Register admin ViewSets for transactional models (Activity, Comment, Reaction).
Inject global admin CSS/JS for field help tooltips.
"""

import os

from django.conf import settings
from django.templatetags.static import static
from django.urls import path, reverse
from django.utils.html import format_html
from django.utils.translation import gettext
from django.utils.translation import gettext_lazy as _

from wagtail import hooks
from wagtail.admin.menu import AdminOnlyMenuItem
from wagtail.admin.ui.components import Component
from wagtail.log_actions import LogFormatter

from apps.core.admin import activity_viewset, comment_viewset, reaction_viewset
from apps.core.vulnerabilities import open_vulnerabilities


@hooks.register("register_icons")
def register_custom_icons(icons):
    icons.append("wagtailadmin/icons/bolt.svg")
    return icons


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
        '<script src="{}"></script>',
        static("js/admin_colorpicker.js"),
    )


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


# ── Icon picker (Font Awesome 6) ──────────────────────────────────────────

FA_CSS = "https://cdnjs.cloudflare.com/ajax/libs/font-awesome/6.7.2/css/all.min.css"


@hooks.register("insert_global_admin_css")
def admin_iconpicker_css():
    return format_html(
        '<link rel="stylesheet" href="{fa}" crossorigin="anonymous">'
        '<link rel="stylesheet" href="{picker}">',
        fa=FA_CSS,
        picker=static("css/admin_iconpicker.css"),
    )


@hooks.register("insert_global_admin_js")
def admin_iconpicker_js():
    return format_html(
        '<script src="{src}" data-msg-choose="{choose}" data-msg-clear="{clear}"'
        ' data-msg-search="{search}" data-msg-empty="{empty}"></script>',
        src=static("js/admin_iconpicker.js"),
        choose=gettext("Choose icon"),
        clear=gettext("Clear icon"),
        search=gettext("Search icons…"),
        empty=gettext("No icons found"),
    )
