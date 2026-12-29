"""File storage for files that must not be public."""

import os

from django.conf import settings
from django.core.files.storage import FileSystemStorage


class PrivateMediaStorage(FileSystemStorage):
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
