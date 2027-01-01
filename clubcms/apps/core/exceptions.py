"""Errors that the pages of the site explain to the visitor."""

from django.core.exceptions import PermissionDenied


class AccessDenied(PermissionDenied):
    """
    A refusal whose text is for the visitor, already in their language.

    The page of the 403 shows it. The text of any other ``PermissionDenied`` stays hidden:
    the libraries write theirs for the developers.

    With a ``refusal`` of apps/members/access.py the page also has its links.
    """

    def __init__(self, text, refusal=None):
        super().__init__(text)
        self.refusal = refusal
