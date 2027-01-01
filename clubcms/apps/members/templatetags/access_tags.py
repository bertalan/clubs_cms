"""The links next to a refusal of ``apps/members/access.py``."""

from urllib.parse import urlencode

from django import template
from django.urls import reverse
from django.utils.translation import gettext_lazy as _
from wagtail.models import Locale

register = template.Library()


def _login(request):
    there = urlencode({"next": request.get_full_path()}, safe="/")
    return f"{reverse('account_login')}?{there}"


def _section(name):
    """The address of the section of the site, or "" where the club has none."""

    def address(request):
        from apps.website import models

        page = getattr(models, name).for_visitor(request, Locale.get_active())
        return page.get_url(request) if page else ""

    return address


LINKS = {
    "login": (_("Log in"), _login),
    "join": (_("Become a Member"), _section("MembershipPlansPage")),
    "plans": (_("View Membership Plans"), _section("MembershipPlansPage")),
    "renew": (_("Renew this membership"), _section("MembershipPlansPage")),
    "contact": (_("Contact us"), _section("ContactPage")),
}


@register.inclusion_tag("includes/ways_out.html", takes_context=True)
def ways_out(context, refusal):
    request = context["request"]
    found = [(label, address(request)) for label, address in map(LINKS.get, refusal.ways_out)]
    found.append((refusal.admin_label, refusal.admin_url))
    return {"links": [link for link in found if link[1]]}
