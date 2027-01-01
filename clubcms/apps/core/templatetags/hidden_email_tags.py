"""An email address for people, and not for the programs that collect addresses."""

import base64
from urllib.parse import urlencode

from django import template
from django.template.loader import render_to_string
from django.utils.safestring import mark_safe
from django.utils.translation import get_language
from django.utils.translation import gettext as _
from wagtail.models import Locale

from apps.core import hidden_addresses

register = template.Library()

# The place of the form in the contact page.
FORM = "contact-form"


def _contact_page(request):
    """Once for each request: a page can have more than one address."""
    from apps.website.models import ContactPage

    if not hasattr(request, "_contact_page_url"):
        page = ContactPage.for_visitor(request, Locale.get_active())
        request._contact_page_url = page.get_url(request) if page else ""
    return request._contact_page_url


@register.inclusion_tag("includes/hidden_email.html", takes_context=True)
def hidden_email(context, address, label="", subject="", message="", by_form=True):
    """
    A link that shows *address* when a person acts on it. The page has it only in base64.

    With a *message* the link opens the email program with the text ready. The script is
    static/js/hidden-email.js.

    Without JavaScript the link goes to the contact page. Where there is none, or the form
    does not reach who has this address (``by_form=False``), the address is spelled in
    words: "ada [at] club [dot] example". That of a message only receives, and never is.

    Usage::

        {% hidden_email club.email %}
    """
    request = context.get("request")
    contact = _contact_page(request) if request and by_form else ""
    if contact:
        query = f"?{urlencode({'subject': subject})}" if subject else ""
        contact = f"{contact}{query}#{FORM}"
    only_address = str(address).partition("?")[0]
    return {
        "code": base64.b64encode(str(address).encode()).decode(),
        "contact": contact,
        "label": label or _("Show the email"),
        "subject": subject,
        "message": message,
        "spelled": "" if contact or message else hidden_addresses.spelled(only_address),
    }


@register.tag
def hide_addresses(parser, token):
    """
    Hides the addresses in what is between the tags, for texts that staff write.

    The public pages have it from base_public.html. See apps/core/hidden_addresses.py.
    """
    nodes = parser.parse(("endhide_addresses",))
    parser.delete_first_token()
    return HiddenAddresses(nodes)


class HiddenAddresses(template.Node):
    def __init__(self, nodelist):
        self.nodelist = nodelist

    def render(self, context):
        def link(address, words="", classes="", style=""):
            values = hidden_email(context, address, label=mark_safe(words))
            values |= {"named": bool(words), "classes": classes, "style": style}
            # The text around it can be in the language of a page that is not translated.
            values["language"] = "" if words else get_language()
            return render_to_string("includes/hidden_email.html", values).strip()

        return hidden_addresses.hide(self.nodelist.render(context), link)
