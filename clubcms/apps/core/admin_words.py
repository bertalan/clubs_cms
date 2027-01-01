"""
Words in the panel, where Wagtail shows None, True and False.

The lists, the details and the forms of the site use these.
"""

from django.utils.text import capfirst
from django.utils.translation import gettext as _
from wagtail.admin.panels import FieldPanel
from wagtail.admin.ui.fields import BaseFieldDisplay
from wagtail.admin.ui.tables import Column
from wagtail.admin.views import generic


def _yes_or_no(value):
    return (_("Yes") if value else _("No")) if isinstance(value, bool) else value


class YesNoColumn(Column):
    """A column for a field that is on or off, with its name and sorted by it."""

    def __init__(self, model, name):
        label = capfirst(model._meta.get_field(name).verbose_name)
        super().__init__(name, label=label, sort_key=name)

    def get_value(self, instance):
        return _yes_or_no(super().get_value(instance))


class InspectView(generic.InspectView):
    def get_field_display_value(self, field_name, field):
        value = super().get_field_display_value(field_name, field)
        # A picture or a document comes inside the component that shows it.
        content = value.value if isinstance(value, BaseFieldDisplay) else value
        return "-" if content is None or content == "" else _yes_or_no(value)


class ReadOnlyPanel(FieldPanel):
    """For ``read_only``: nothing where there is no value."""

    def format_value_for_display(self, value):
        return "" if value is None else super().format_value_for_display(value)
