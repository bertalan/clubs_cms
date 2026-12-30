from django.apps import AppConfig
from django.utils.translation import gettext_lazy as _


class WebsiteConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "apps.website"
    verbose_name = _("Website")

    def ready(self):
        from wagtail.signals import page_published

        from . import signals  # noqa: F401

        page_published.connect(signals.approve_pending_cover)
        page_published.connect(signals.on_news_page_published)
