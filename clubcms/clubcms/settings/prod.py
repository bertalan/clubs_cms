"""
Production settings for ClubCMS.
"""

import os

from .base import *  # noqa: F401, F403
from .base import env_list

DEBUG = False

ALLOWED_HOSTS = env_list("ALLOWED_HOSTS")

SECRET_KEY = os.environ["SECRET_KEY"]

# --------------------------------------------------------------------------
# Security
# --------------------------------------------------------------------------

# nginx invia X-Forwarded-Proto — Django deve fidarsi di questo header
SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")
SECURE_SSL_REDIRECT = True
SECURE_HSTS_SECONDS = 31536000
SECURE_HSTS_INCLUDE_SUBDOMAINS = True
SECURE_HSTS_PRELOAD = True
SECURE_CONTENT_TYPE_NOSNIFF = True
SESSION_COOKIE_SECURE = True
SESSION_COOKIE_AGE = 86400  # 24 hours
CSRF_COOKIE_SECURE = True
CSRF_COOKIE_HTTPONLY = True
CSRF_TRUSTED_ORIGINS = env_list("CSRF_TRUSTED_ORIGINS")
X_FRAME_OPTIONS = "DENY"

# --------------------------------------------------------------------------
# Static files (whitenoise)
# --------------------------------------------------------------------------

MIDDLEWARE.insert(1, "whitenoise.middleware.WhiteNoiseMiddleware")  # noqa: F405
STORAGES = {
    "default": {
        "BACKEND": "apps.core.storage.MediaStorage",
    },
    "staticfiles": {
        "BACKEND": "whitenoise.storage.CompressedManifestStaticFilesStorage",
    },
}

# --------------------------------------------------------------------------
# Email (SMTP)
# --------------------------------------------------------------------------

EMAIL_BACKEND = "django.core.mail.backends.smtp.EmailBackend"
if DEMO_SITE:  # noqa: F405
    EMAIL_BACKEND = "apps.core.mail.DemoSiteBackend"
EMAIL_HOST = os.environ.get("EMAIL_HOST", "")
EMAIL_PORT = int(os.environ.get("EMAIL_PORT", "587"))
EMAIL_USE_TLS = True
EMAIL_HOST_USER = os.environ.get("EMAIL_USER", "")
EMAIL_HOST_PASSWORD = os.environ.get("EMAIL_PASSWORD", "")
# Seconds. Some emails leave during a request, which gunicorn stops after 30.
EMAIL_TIMEOUT = 10
# Without the variable the sender is on the main domain, and a check asks to set it.
_domain = next((host for host in ALLOWED_HOSTS if host != "*"), "localhost").lstrip(".")
DEFAULT_FROM_EMAIL = os.environ.get("DEFAULT_FROM_EMAIL") or f"noreply@{_domain}"

# --------------------------------------------------------------------------
# Logging
# --------------------------------------------------------------------------

LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "handlers": {
        "console": {
            "class": "logging.StreamHandler",
        },
    },
    "loggers": {
        "django.request": {
            "handlers": ["console"],
            "level": "ERROR",
            "propagate": True,
        },
    },
}
