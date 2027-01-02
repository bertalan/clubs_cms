"""
Base settings for ClubCMS project.
Common settings shared across all environments.
"""

import os
from pathlib import Path
from urllib.parse import unquote
from zoneinfo import available_timezones

from django.core.exceptions import ImproperlyConfigured
from django.urls import reverse_lazy

# Build paths inside the project like this: BASE_DIR / 'subdir'.
BASE_DIR = Path(__file__).resolve().parent.parent.parent


def env_list(name, default=""):
    """Comma-separated env var as a list, without empty items."""
    return [v.strip() for v in os.environ.get(name, default).split(",") if v.strip()]


def database_from_url(url):
    """
    The database at postgres://user:password@host:port/name.

    Special characters may be percent-encoded. An empty address means a local
    SQLite file; any other one is an error, because the site would start empty.
    """
    if not url:
        return {
            "ENGINE": "django.db.backends.sqlite3",
            "NAME": BASE_DIR / "db.sqlite3",
        }
    if not url.startswith(("postgres://", "postgresql://")):
        # Without the value: it may hold a password.
        raise ImproperlyConfigured(
            "DATABASE_URL must start with postgres:// or postgresql://"
        )
    # Not urlsplit(): it cuts a password that has "#", "?" or "/" in it.
    credentials, _, address = url.partition("://")[2].rpartition("@")
    user, _, password = credentials.partition(":")
    host_port, _, name = address.partition("/")
    host, _, port = host_port.partition(":")
    return {
        "ENGINE": "django.db.backends.postgresql",
        "NAME": unquote(name) or "clubcms",
        "USER": unquote(user),
        "PASSWORD": unquote(password),
        "HOST": host,
        "PORT": port or "5432",
    }


# SECURITY WARNING: keep the secret key used in production secret!
SECRET_KEY = os.environ.get(
    "SECRET_KEY", "django-insecure-change-me-in-production"
)

# SECURITY WARNING: don't run with debug turned on in production!
DEBUG = os.environ.get("DEBUG", "False").lower() in ("true", "1", "yes")

ALLOWED_HOSTS = env_list("ALLOWED_HOSTS", "localhost,127.0.0.1")

# A site to try ClubCMS: superusers can replace all its content with new demo data,
# and visitors can try the themes from a menu in the footer.
# Never on a site with real members.
DEMO_SITE = os.environ.get("DEMO_SITE", "False").lower() in ("true", "1", "yes")
# Every so many minutes a demo site deletes everything and loads the demo again. 0 is
# never. It starts only after a superuser did it once by hand: see apps/core/demo/.
DEMO_RESET_MINUTES = int(os.environ.get("DEMO_RESET_MINUTES") or 0)
# Whom a visitor can ask about the data: an email address, a web address or a name.
# The page about them shows it.
DEMO_CONTACT = os.environ.get("DEMO_CONTACT", "").strip()
# What a visitor of a demo site can upload. A photo can be larger than the other
# files, because the site keeps only a copy within this width and height, or this
# height and width. The total is for all the visitors between two reloads.
DEMO_PHOTO_MAX_MB = int(os.environ.get("DEMO_PHOTO_MAX_MB") or 8)
DEMO_PHOTO_WIDTH = int(os.environ.get("DEMO_PHOTO_WIDTH") or 1920)
DEMO_PHOTO_HEIGHT = int(os.environ.get("DEMO_PHOTO_HEIGHT") or 1080)
DEMO_UPLOAD_MAX_MB = int(os.environ.get("DEMO_UPLOAD_MAX_MB") or 2)
DEMO_UPLOAD_MAX_FILES = int(os.environ.get("DEMO_UPLOAD_MAX_FILES") or 2)
DEMO_UPLOAD_TOTAL_MB = int(os.environ.get("DEMO_UPLOAD_TOTAL_MB") or 50)
WAGTAILDOCS_DOCUMENT_FORM_BASE = "apps.core.document_forms.DocumentForm"
if DEMO_SITE:
    FILE_UPLOAD_HANDLERS = ["apps.core.demo.uploads.DemoUploadHandler"]
    WAGTAILIMAGES_MAX_UPLOAD_SIZE = DEMO_PHOTO_MAX_MB * 1024 * 1024
    WAGTAILDOCS_DOCUMENT_FORM_BASE = "apps.core.demo.forms.DocumentForm"
    WAGTAIL_PASSWORD_RESET_ENABLED = False  # the email would never arrive

# Once a week the worker asks a public database, OSV, if the installed libraries have
# known vulnerabilities. Only the names and the versions of the libraries leave the site.
VULNERABILITY_CHECK = os.environ.get("VULNERABILITY_CHECK", "True").lower() in (
    "true", "1", "yes"
)

# Two-step verification for the people who can enter the admin: "required", "optional",
# or the day from which it is required, such as 2027-02-28. See apps/members/two_step.py.
STAFF_TWO_STEP = os.environ.get("STAFF_TWO_STEP") or "required"

# Earlier values of SECRET_KEY. It also encrypts the secrets of two-step verification and
# the keys of outside services, which stay readable after a change only while the value
# of before is here.
SECRET_KEY_FALLBACKS = env_list("SECRET_KEY_FALLBACKS")

# --------------------------------------------------------------------------
# Application definition
# --------------------------------------------------------------------------

INSTALLED_APPS = [
    # Django
    "apps.members.django_admin.AdministratorsConfig",  # django.contrib.admin
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "django.contrib.sitemaps",  # template sitemap.xml used by wagtail.contrib.sitemaps
    "django.contrib.postgres",  # required by wagtailsearch (SearchVectorField/GinIndex)
    # Wagtail
    "wagtail.contrib.forms",
    "wagtail.contrib.redirects",
    "wagtail.contrib.routable_page",
    "wagtail.contrib.settings",
    "wagtail.contrib.sitemaps",
    "wagtail.embeds",
    "wagtail.sites",
    "apps.members.users_app.UsersConfig",  # wagtail.users
    "wagtail.snippets",
    "wagtail.documents",
    "wagtail.images",
    "wagtail.search",
    "wagtail.admin",
    "wagtail",
    # Multi-language
    "wagtail_localize",
    "wagtail_localize.locales",
    # Utilities
    "taggit",
    "modelcluster",
    # Background tasks
    "django_q",
    # Project apps
    "apps.core",
    "apps.website",
    "apps.members",
    "apps.events",
    "apps.federation",
    "apps.notifications",
    "apps.mutual_aid",
    "apps.places",
]

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.locale.LocaleMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
    "wagtail.contrib.redirects.middleware.RedirectMiddleware",
]

ROOT_URLCONF = "clubcms.urls"
# The other pages that say no are the handlers in clubcms/urls.py.
CSRF_FAILURE_VIEW = "apps.core.views_errors.csrf_failure"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [BASE_DIR / "templates"],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.debug",
                "django.template.context_processors.request",
                "django.template.context_processors.i18n",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
                "wagtail.contrib.settings.context_processors.settings",
            ],
        },
    },
]

WSGI_APPLICATION = "clubcms.wsgi.application"

# --------------------------------------------------------------------------
# Database
# --------------------------------------------------------------------------

DATABASE_URL = os.environ.get(
    "DATABASE_URL", "postgres://postgres:postgres@db:5432/clubcms"
)

DATABASES = {"default": database_from_url(DATABASE_URL)}

# --------------------------------------------------------------------------
# Custom user model
# --------------------------------------------------------------------------

AUTH_USER_MODEL = "members.ClubUser"

# --------------------------------------------------------------------------
# Password validation
# --------------------------------------------------------------------------

AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator"},
    {"NAME": "apps.members.password_rules.MinimumLengthValidator", "OPTIONS": {"min_length": 12}},
    {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"},
    {"NAME": "django.contrib.auth.password_validation.NumericPasswordValidator"},
]

# --------------------------------------------------------------------------
# Authentication backends
# --------------------------------------------------------------------------

AUTHENTICATION_BACKENDS = [
    "django.contrib.auth.backends.ModelBackend",
]

# --------------------------------------------------------------------------
# django-allauth (optional — activated if installed)
# --------------------------------------------------------------------------

try:
    import allauth  # noqa: F401

    INSTALLED_APPS += [
        "django.contrib.sites",
        "allauth",
        "allauth.account",
        "allauth.mfa",
        "allauth.socialaccount",
    ]

    AUTHENTICATION_BACKENDS += [
        "allauth.account.auth_backends.AuthenticationBackend",
    ]

    MIDDLEWARE += [
        "allauth.account.middleware.AccountMiddleware",
        "apps.members.middleware.TwoStepMiddleware",
    ]

    SITE_ID = 1

    # allauth configuration
    ACCOUNT_ADAPTER = "apps.members.adapter.AccountAdapter"
    ACCOUNT_LOGIN_METHODS = {"email", "username"}
    ACCOUNT_SIGNUP_FIELDS = [
        "email*",
        "username*",
        "password1*",
        "password2*",
    ]
    ACCOUNT_EMAIL_VERIFICATION = "mandatory"
    ACCOUNT_SESSION_REMEMBER = True
    ACCOUNT_UNIQUE_EMAIL = True
    ACCOUNT_LOGIN_ON_PASSWORD_RESET = True
    ACCOUNT_LOGOUT_ON_GET = False
    # A change of the addresses asks for the password, like the two-step verification and
    # "Your data". Staff change theirs there too: one page, with one rule.
    ACCOUNT_REAUTHENTICATION_REQUIRED = True
    WAGTAIL_EMAIL_MANAGEMENT_ENABLED = False
    ACCOUNT_FORMS = {
        "signup": "apps.members.forms.RegistrationForm",
        "reset_password": "apps.members.password_reset.MemberResetForm",
    }
    # Who asks for a new password for an address without an account reads the same answer,
    # and the address gets no email: a stranger could write to anybody.
    ACCOUNT_EMAIL_UNKNOWN_ACCOUNTS = False
    # Every way to sign up asks for the declaration of age. With a social account allauth
    # would make the user without showing a form.
    ACCOUNT_SIGNUP_FORM_CLASS = "apps.members.signup.AdultDeclarationForm"
    SOCIALACCOUNT_AUTO_SIGNUP = False
    # Only those about two-step verification: see AccountAdapter.
    ACCOUNT_EMAIL_NOTIFICATIONS = True

    # Two-step verification
    MFA_ADAPTER = "apps.members.adapter.MFAAdapter"
    MFA_SUPPORTED_TYPES = ["totp", "webauthn", "recovery_codes"]
    MFA_RECOVERY_CODES_SHOW_ONCE = True
    # Also the code before and the one after: for who types slowly, or has a phone with
    # a clock that is not exact.
    MFA_TOTP_TOLERANCE = 1
    # two_step.reason_against() refuses the members, but not the staff.
    MFA_ALLOW_UNVERIFIED_EMAIL = True

except ImportError:
    pass

# Only on a demo site: elsewhere it removes itself at the start. Always the last one: it
# runs the view of a form with files by itself, so what comes after it would not check it.
MIDDLEWARE += ["apps.core.demo.middleware.DemoSiteMiddleware"]

# --------------------------------------------------------------------------
# Internationalization
# --------------------------------------------------------------------------

LANGUAGE_CODE = "en"
TIME_ZONE = "Europe/Rome"
USE_I18N = True
USE_TZ = True
# The list of "My account". These two are not places, and at the first one the script of
# that page stops with an error.
WAGTAIL_USER_TIME_ZONES = sorted(available_timezones() - {"localtime", "Factory"})

WAGTAIL_I18N_ENABLED = True
WAGTAIL_CONTENT_LANGUAGES = LANGUAGES = [
    ("en", "English"),
    ("it", "Italiano"),
    ("de", "Deutsch"),
    ("fr", "Français"),
    ("es", "Español"),
]

# The first is the one that makemessages fills.
LOCALE_PATHS = [BASE_DIR / "locale", BASE_DIR / "clubcms" / "formats" / "locale"]
# How each language writes a date. See docs/i18n-seo.md.
FORMAT_MODULE_PATH = "clubcms.formats"

# --------------------------------------------------------------------------
# Static files (CSS, JavaScript, Images)
# --------------------------------------------------------------------------

STATIC_URL = "/static/"
STATIC_ROOT = BASE_DIR / "staticfiles"

# --------------------------------------------------------------------------
# Themes. See docs/themes.md.
# --------------------------------------------------------------------------

# Each folder holds one subfolder for each theme.
THEME_DIRS = [BASE_DIR / "themes"]
# The fonts of a theme are at /static/themes/<slug>/fonts/.
STATICFILES_DIRS = [
    BASE_DIR / "static",
    *(("themes", folder) for folder in THEME_DIRS),
]
STATICFILES_FINDERS = [
    "django.contrib.staticfiles.finders.FileSystemFinder",
    "django.contrib.staticfiles.finders.AppDirectoriesFinder",
    # For the sites that are light or dark like the device of the visitor.
    "apps.core.theming.automatic.AutomaticStylesheets",
]
# In place of a theme that is missing or has errors.
FALLBACK_THEME = "velocity"

MEDIA_URL = "/media/"
MEDIA_ROOT = BASE_DIR / "media"

# Files without a public URL, such as photos waiting for approval. Keep this
# folder outside MEDIA_ROOT and outside everything the web server serves.
PRIVATE_MEDIA_ROOT = Path(
    os.environ.get("PRIVATE_MEDIA_ROOT") or BASE_DIR / "private_media"
)

STORAGES = {
    "default": {"BACKEND": "apps.core.storage.MediaStorage"},
    "staticfiles": {
        "BACKEND": "django.contrib.staticfiles.storage.StaticFilesStorage",
    },
}

# --------------------------------------------------------------------------
# Default primary key field type
# --------------------------------------------------------------------------

DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

# --------------------------------------------------------------------------
# Wagtail settings
# --------------------------------------------------------------------------

# Largest photo that a member can send, in pixels: enough for the "50 megapixels"
# of phones and cameras. Formats that need more memory have a lower limit, a part of
# this one: see apps/core/images.py. Measured at the limits, one photo needs 100 MB
# as a camera JPEG and at most 330 MB in any other format.
PHOTO_MAX_PIXELS = 52_000_000
# The images of the staff have the same limits and lose their metadata in the same
# way. Before that, Wagtail checks this limit and decodes them at full size: up to
# 390 MB as JPEG or PNG and 770 MB as WebP. Its own default is 128 million.
WAGTAILIMAGES_MAX_IMAGE_PIXELS = PHOTO_MAX_PIXELS
WAGTAILIMAGES_IMAGE_FORM_BASE = "apps.core.image_forms.CleanImageForm"
# The formats that this form can clean.
WAGTAILIMAGES_EXTENSIONS = ["avif", "gif", "jpg", "jpeg", "png", "webp"]
# The original file stays AVIF. The copies that the pages show are WebP: they also
# appear in emails and link previews, where many programs do not read AVIF.
WAGTAILIMAGES_FORMAT_CONVERSIONS = {"avif": "webp"}

WAGTAIL_SITE_NAME = "Club CMS"
# The list of members in the admin would send a hash of every email to Gravatar.
WAGTAIL_GRAVATAR_PROVIDER_URL = None
WAGTAILADMIN_USER_LOGIN_FORM = "apps.members.login_forms.WagtailAdminLoginForm"
WAGTAILADMIN_BASE_URL = os.environ.get(
    "WAGTAILADMIN_BASE_URL", "http://localhost:8000"
)

# --------------------------------------------------------------------------
# Email
# --------------------------------------------------------------------------

EMAIL_BACKEND = "django.core.mail.backends.console.EmailBackend"
DEFAULT_FROM_EMAIL = os.environ.get(
    "DEFAULT_FROM_EMAIL", "noreply@example.com"
)
# Emails to members who have not chosen a language: one of LANGUAGES.
MEMBER_EMAIL_LANGUAGE = os.environ.get("MEMBER_EMAIL_LANGUAGE") or LANGUAGE_CODE
# A notification that waits longer than this is no longer sent.
NOTIFICATION_MAX_AGE_HOURS = int(
    os.environ.get("NOTIFICATION_MAX_AGE_HOURS") or 48
)

# --------------------------------------------------------------------------
# Federation settings
# --------------------------------------------------------------------------

# The exchange is switched on in the site settings, not here.
FEDERATION_OUR_CLUB_CODE = os.environ.get("FEDERATION_OUR_CLUB_CODE", "")
FEDERATION_OUR_CLUB_NAME = os.environ.get("FEDERATION_OUR_CLUB_NAME", "")

FEDERATION_SETTINGS = {
    "SYNC_INTERVAL": 60 * 60 * 2,
    "REQUEST_MAX_AGE": 300,
    "MAX_EVENTS_PER_SYNC": 100,
    "SHARE_INTEREST_COUNTS": True,
    "INTEREST_SYNC_INTERVAL": 60 * 15,
    "FETCH_FUTURE_DAYS": 365,
    "RATE_LIMIT_REQUESTS": 60,
}

# --------------------------------------------------------------------------
# Background tasks (django-q2)
# --------------------------------------------------------------------------

Q_CLUSTER = {
    "name": "clubcms",
    "workers": 2,
    "recycle": 500,
    "timeout": 60,
    "retry": 120,
    "queue_limit": 50,
    "bulk": 10,
    "orm": "default",
    # After a stop of the worker a periodic job runs once, not once for each missed time.
    "catch_up": False,
}

# --------------------------------------------------------------------------
# Push notifications (VAPID)
# --------------------------------------------------------------------------

WEBPUSH_SETTINGS = {
    "VAPID_PUBLIC_KEY": os.environ.get("VAPID_PUBLIC_KEY", ""),
    "VAPID_PRIVATE_KEY": os.environ.get("VAPID_PRIVATE_KEY", ""),
    "VAPID_ADMIN_EMAIL": os.environ.get("VAPID_ADMIN_EMAIL", ""),
}

# --------------------------------------------------------------------------
# Login / Logout
# --------------------------------------------------------------------------

LOGIN_URL = reverse_lazy("account_login")
# The home page in the language of the page: "/" would follow the browser.
LOGIN_REDIRECT_URL = LOGOUT_REDIRECT_URL = reverse_lazy("wagtail_serve", args=[""])

# --------------------------------------------------------------------------
# Security headers (via SecurityMiddleware)
# --------------------------------------------------------------------------

# Send origin on cross-origin requests so OSM tile servers receive a Referer.
SECURE_REFERRER_POLICY = "strict-origin-when-cross-origin"

# Stripe API version, pinned explicitly. Must match the version pinned by the
# installed stripe-python major (test_stripe_sdk checks it), and the Stripe
# webhook endpoint should use the same version in the Stripe dashboard.
STRIPE_API_VERSION = "2026-09-30.endive"

# Reverse proxies allowed to set X-Real-IP, as addresses or networks (10.0.0.0/24).
# See apps.core.http.get_client_ip.
TRUSTED_PROXY_IPS = env_list("TRUSTED_PROXY_IPS", "127.0.0.1,::1")

# --------------------------------------------------------------------------
# Cache
# --------------------------------------------------------------------------

# Shared by all gunicorn workers and qcluster: rate limits and debounces
# must not live in per-process memory. Table: manage.py createcachetable.
CACHES = {
    "default": {
        "BACKEND": "django.core.cache.backends.db.DatabaseCache",
        "LOCATION": "django_cache",
        # Above this, live entries go too, limit counters included (default 300).
        "OPTIONS": {"MAX_ENTRIES": 10_000},
    }
}
