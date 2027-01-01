"""The look and the links of the HTML emails."""

from django import template

from apps.core.email_links import complete_address
from apps.core.theming.email import look_of_site

register = template.Library()

register.filter("complete_address", complete_address)


@register.simple_tag(takes_context=True)
def email_look(context):
    """
    The colours and the styles of the emails: ``{% email_look as look %}``.

    Who sends many emails at once asks for them only once, and gives them as ``look``.
    """
    return context.get("look") or look_of_site()
