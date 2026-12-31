"""
ClubCMS URL Configuration.

URL path segments are translatable via gettext_lazy so that each language
gets its own natural paths, e.g. /it/eventi/partner/ vs /en/events/partner/.
"""

from django.conf import settings
from django.conf.urls.i18n import i18n_patterns
from django.conf.urls.static import static
from django.contrib import admin
from django.contrib.auth.views import LoginView
from django.urls import include, path, re_path
from django.utils.translation import gettext_lazy as _
from django.views.decorators.cache import never_cache

from wagtail import urls as wagtail_urls
from wagtail.admin import urls as wagtailadmin_urls
from wagtail.contrib.sitemaps.views import sitemap
from wagtail.documents import urls as wagtaildocs_urls
from wagtail.images.views.serve import ServeView

from apps.core.sitemaps import MultilingualSitemap
from apps.core.views import HealthCheckView, PWAManifestView, PWAOfflineView, PWAServiceWorkerView, RobotsTxtView
from apps.members.login_forms import DjangoAdminLoginForm, PrivatePageLoginForm
from apps.members.password_views import (
    AdminPasswordResetView,
    document_password,
    page_password,
)

admin.site.login_form = DjangoAdminLoginForm

# Non-i18n URLs (admin, API, documents - no language prefix)
urlpatterns = [
    path("health/", HealthCheckView.as_view(), name="health-check"),
    # PWA
    path("manifest.json", PWAManifestView.as_view(), name="pwa-manifest"),
    path("sw.js", PWAServiceWorkerView.as_view(), name="pwa-sw"),
    path("offline/", PWAOfflineView.as_view(), name="pwa-offline"),
    # SEO: robots.txt and sitemap.xml must be at the root
    path("robots.txt", RobotsTxtView.as_view(), name="robots-txt"),
    path(
        "sitemap.xml",
        sitemap,
        {"sitemaps": {"pages": MultilingualSitemap}},
        name="sitemap-xml",
    ),
    path("django-admin/", admin.site.urls),
    path("admin/password_reset/", never_cache(AdminPasswordResetView.as_view())),
    path("admin/", include(wagtailadmin_urls)),
    path(
        "documents/authenticate_with_password/<int:restriction_id>/", document_password
    ),
    path("documents/", include(wagtaildocs_urls)),
    # A version of a photo, made when it is asked for. The address is signed: only the
    # ones that a page writes work (website/templatetags/photo_tags.py).
    re_path(
        r"^images/([^/]*)/(\d*)/([^/]*)/[^/]*$",
        ServeView.as_view(action="redirect"),
        name="photo_version",
    ),
    # Language switcher helper
    path("i18n/", include("django.conf.urls.i18n")),
]

# Federation API urls (if federation app is installed)
if settings.FEDERATION_ENABLED:
    urlpatterns += [
        path("api/federation/", include("apps.federation.urls_api")),
    ]

# Build i18n URL list (order matters — Wagtail catch-all must be last)
# Path segments wrapped in _() are translated per-language via .po files.
_i18n_urls = [
    # Member account pages (card/pdf, card/qr, card/barcode only — binary files)
    # All HTML account views are served by MembersAreaPage (RoutablePageMixin).
    path(_("account/"), include("apps.members.urls")),
    # Events (registration, favorites, ICS)
    path(_("events/"), include("apps.events.urls")),
    # Website views (verification, uploads, moderation)
    path("", include("apps.website.urls")),
    # Notifications (unsubscribe, push, history)
    path(_("notifications/"), include("apps.notifications.urls")),
    # Core feeds, robots.txt
    path("", include("apps.core.urls")),
    # Sitemap (also available at root /sitemap.xml above)
]

# django-allauth routes (login, signup, logout, password reset)
# Must be before Wagtail catch-all so allauth URLs resolve correctly
try:
    import allauth  # noqa: F401

    _i18n_urls.append(path("account/", include("allauth.urls")))
except ImportError:
    pass

# Same URLs as in wagtail_urls, where wrong passwords have no limit.
_i18n_urls += [
    path(
        "_util/login/",
        LoginView.as_view(
            template_name="wagtailcore/login.html",
            authentication_form=PrivatePageLoginForm,
        ),
    ),
    path(
        "_util/authenticate_with_password/<int:restriction_id>/<int:page_id>/",
        page_password,
    ),
]

# Wagtail pages (must be last — catch-all)
_i18n_urls.append(path("", include(wagtail_urls)))

# i18n URLs (all public-facing - prefixed with /it/, /en/, etc.)
urlpatterns += i18n_patterns(*_i18n_urls, prefix_default_language=True)

# Serve media files in development
if settings.DEBUG:
    urlpatterns += static(settings.MEDIA_URL, document_root=settings.MEDIA_ROOT)

    # Debug toolbar
    try:
        import debug_toolbar  # noqa: F401

        urlpatterns = [
            path("__debug__/", include("debug_toolbar.urls")),
        ] + urlpatterns
    except ImportError:
        pass
