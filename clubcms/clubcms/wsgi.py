"""
WSGI config for ClubCMS project.
"""

import os

from django.core.wsgi import get_wsgi_application

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "clubcms.settings.prod")

application = get_wsgi_application()

from apps.core.demo import automatic  # noqa: E402  (it needs the apps)

automatic.start_web()
