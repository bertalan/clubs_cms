"""The rules for a new password that are not as Django has them."""

from django.contrib.auth import password_validation
from django.utils.translation import ngettext


class MinimumLengthValidator(password_validation.MinimumLengthValidator):
    """
    The same rule, with the message in our own catalogues.

    Django changed the wording, and some of its catalogues, such as the Italian one, still
    translate the old one: the message stayed in English.
    """

    def get_error_message(self):
        return ngettext(
            "This password is too short. It must contain at least %(min_length)d character.",
            "This password is too short. It must contain at least %(min_length)d characters.",
            self.min_length,
        ) % {"min_length": self.min_length}
