"""Where the site keeps the files that people send."""

import os

from django.conf import settings
from django.core.files.storage import FileSystemStorage

from apps.core.demo import uploads


class DemoLimitsMixin:
    """A visitor of a demo site can only leave there small files, and not many."""

    def _save(self, name, content):
        visit = uploads.current_visit()
        if not visit:
            return super()._save(name, content)
        with uploads.room_for(name, content) as content:
            name = super()._save(name, content)
        visit.add(self, name)
        return name


class MediaStorage(DemoLimitsMixin, FileSystemStorage):
    """The public files."""


class PrivateMediaStorage(DemoLimitsMixin, FileSystemStorage):
    """
    Files under PRIVATE_MEDIA_ROOT: no URL, readable by the application only.

    The view that serves one must check who is asking.
    """

    def __init__(self):
        super().__init__(file_permissions_mode=0o600, directory_permissions_mode=0o700)

    # Not cached, unlike in the parent class: the tests change the setting.
    @property
    def base_location(self):
        return settings.PRIVATE_MEDIA_ROOT

    @property
    def location(self):
        return os.path.abspath(self.base_location)

    def url(self, name):
        # The parent class would build one from MEDIA_URL.
        raise ValueError("Private files have no URL.")
