"""
Texts that Django and Wagtail show, and that they do not have in all our languages.

makemessages finds them here, so they go in our catalogs, which come before the others.
"""

from django.utils.translation import gettext_noop

LIBRARY_TEXTS = [
    gettext_noop("- Select an option -"),  # The empty choice of a field
]
