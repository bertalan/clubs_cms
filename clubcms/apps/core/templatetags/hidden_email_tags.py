"""An email address for people, and not for the programs that collect addresses."""

import base64
from urllib.parse import urlencode

from django import template
from django.utils.translation import gettext as _
from wagtail.models import Locale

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
def hidden_email(context, address, label="", subject="", message=""):
    """
    A link that shows *address* when a person acts on it. The page has it only in base64.

    With a *message* the link opens the email program with the text ready. The script is
    static/js/hidden-email.js. Without JavaScript the link goes to the contact page.

    Usage::

        {% hidden_email club.email %}
    """
    request = context.get("request")
    contact = _contact_page(request) if request else ""
    if contact:
        query = f"?{urlencode({'subject': subject})}" if subject else ""
        contact = f"{contact}{query}#{FORM}"
    return {
        "code": base64.b64encode(str(address).encode()).decode(),
        "contact": contact,
        "label": label or _("Show the email"),
        "subject": subject,
        "message": message,
        # Without JavaScript and without a contact page. The address of a message stays hidden.
        "spelled": "" if contact or message else str(address).replace("@", " [at] ").replace(".", " [dot] "),
    }
