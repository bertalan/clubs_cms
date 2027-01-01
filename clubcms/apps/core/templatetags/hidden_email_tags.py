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
    spelled = str(address).replace("@", " [at] ").replace(".", " [dot] ")
    return {
        "code": base64.b64encode(str(address).encode()).decode(),
        "contact": contact,
        "label": label or _("Show the email"),
        "subject": subject,
        "message": message,
        "spelled": "" if contact or message else spelled,
    }
