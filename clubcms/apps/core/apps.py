from django.apps import AppConfig
from django.utils.translation import gettext_lazy as _


class CoreConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "apps.core"
    verbose_name = _("Core")

    def ready(self):
        import filetype
        from django.db.models.signals import post_migrate

        from . import checks  # noqa: F401
        from .images import AnimatedAvif, AnimatedPng
        from .schedules import sync_schedules
        from .theming.sync import sync as sync_themes

        post_migrate.connect(sync_schedules, sender=self)
        post_migrate.connect(sync_themes, sender=self)
        filetype.add_type(AnimatedPng())
        filetype.add_type(AnimatedAvif())
