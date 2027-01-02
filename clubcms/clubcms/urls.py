"""
ClubCMS URL Configuration.

URL path segments are translatable via gettext_lazy so that each language
gets its own natural paths, e.g. /it/eventi/partner/ vs /en/events/partner/.
"""

from django.conf import settings
from django.conf.urls.i18n import i18n_patterns
from django.conf.urls.static import static
from django.contrib import admin
from django.urls import include, path, re_path
from django.utils.translation import gettext_lazy as _
from django.views.decorators.cache import never_cache

from wagtail import urls as wagtail_urls
from wagtail.admin import urls as wagtailadmin_urls
from wagtail.contrib.sitemaps.views import sitemap
from wagtail.documents import urls as wagtaildocs_urls

from apps.core.languages import UNTRANSLATED
from apps.core.sitemaps import MultilingualSitemap
from apps.core.views import (
    FaviconView,
    HealthCheckView,
    PWAManifestView,
    PWAOfflineView,
    PWAServiceWorkerView,
    RobotsTxtView,
)
from apps.core.views_addresses import address_search
from apps.core.views_languages import untranslated_page
from apps.members.login_views import (
    AdminLoginView,
    DjangoAdminLoginView,
    PrivatePageLoginView,
)
from apps.members.password_views import (
    AdminPasswordResetView,
    document_password,
    page_password,
)
from apps.website.views import photo_version

handler403 = "apps.core.views_errors.permission_denied"
handler404 = "apps.core.views_errors.page_not_found"
handler429 = "apps.core.views_errors.too_many_requests"
handler500 = "apps.core.views_errors.server_error"

# Non-i18n URLs (admin, API, documents - no language prefix)
urlpatterns = [
    path("health/", HealthCheckView.as_view(), name="health-check"),
    path("favicon.ico", FaviconView.as_view()),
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
    # Before the original views, which have no limits and no second step
    path("django-admin/login/", never_cache(DjangoAdminLoginView.as_view())),
    path("django-admin/", admin.site.urls),
    path("admin/login/", AdminLoginView.as_view()),
    path("admin/password_reset/", never_cache(AdminPasswordResetView.as_view())),
    path("admin/", include(wagtailadmin_urls)),
    path(
        "documents/authenticate_with_password/<int:restriction_id>/", document_password
    ),
    path("documents/", include(wagtaildocs_urls)),
    # For the scripts of the pages with an address search
    path("address-search/", address_search, name="address_search"),
    re_path(r"^images/([^/]*)/(\d*)/([^/]*)/[^/]*$", photo_version, name="photo_version"),
    # Language switcher helper
    path("i18n/", include("django.conf.urls.i18n")),
    # Answers 404 while the club has the exchange with other clubs switched off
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

# Same URLs as in wagtail_urls, where wrong passwords have no limit and the login
# has no second step.
_i18n_urls += [
    path("_util/login/", PrivatePageLoginView.as_view()),
    path(
        "_util/authenticate_with_password/<int:restriction_id>/<int:page_id>/",
        page_password,
    ),
]

# A page that is not translated, with the menu in this language: /de/it/ride/
_languages = "|".join(code for code, _name in settings.LANGUAGES)
_i18n_urls.append(
    re_path(rf"^({_languages})/((?:[\w\-]+/)*)$", untranslated_page, name=UNTRANSLATED)
)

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
