"""
Links written by hand, in the fields beside a page chooser.

They lead to another site, or to this one without its domain: /events/ or #contacts. The
fields that need the address of another site, such as a social network, stay URLField.
The template tags ``link_attrs`` and ``link_href`` print them.
"""

import re

from django import forms
from django.core.exceptions import ValidationError
from django.core.validators import URLValidator
from django.db import models
from django.utils.translation import gettext_lazy as _
from wagtail.blocks import URLBlock

LINK_HELP = _(
    "Used only when no page is chosen. For a page of this site, choose the page instead: "
    "the link follows it if its address changes. The address of another site starts with "
    "https:// and opens in a new tab. An address of this site starts with /, for example "
    "/events/."
)
LINK_ERROR = _(
    "This address does not work here. Write https://example.com for another site, /events/ "
    "for a page of this site or #contacts for a point of the same page, without spaces."
)

# Browsers read a backslash as a slash and drop tabs and new lines, so /\site.com and
# /<tab>/site.com lead to another site.
_UNSAFE = re.compile(r"[\s\\\x00-\x1f\x7f-\x9f]")
_validate_outside = URLValidator(schemes=["http", "https"], message=LINK_ERROR)


def validate_link(value):
    if _UNSAFE.search(value):
        raise ValidationError(LINK_ERROR, code="invalid")
    is_path = value.startswith("/") and not value.startswith("//")
    is_anchor = value.startswith("#") and value != "#"
    if not (is_path or is_anchor):
        _validate_outside(value)


class LinkFormField(forms.CharField):
    """Not type="url", with which the browser refuses an address without the domain."""

    default_validators = [validate_link]

    def widget_attrs(self, widget):
        return {**super().widget_attrs(widget), "inputmode": "url"}


class LinkField(models.URLField):
    """A URLField for wagtail-localize too, which must not translate the address."""

    default_validators = [validate_link]

    def formfield(self, **kwargs):
        return super().formfield(**{"form_class": LinkFormField, **kwargs})


class LinkBlock(URLBlock):
    """The same for a StreamField."""

    def __init__(
        self,
        required=True,
        help_text=LINK_HELP,
        max_length=None,
        min_length=None,
        validators=(),
        **kwargs,
    ):
        super().__init__(**kwargs)
        self.field = LinkFormField(
            required=required,
            help_text=help_text,
            max_length=max_length,
            min_length=min_length,
            validators=validators,
        )
