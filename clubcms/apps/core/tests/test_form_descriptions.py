"""
A screen reader reads the help and the errors of a field through aria-describedby.

Django writes the ids there by itself; the template has to give the same ids to the texts.
"""

from collections import Counter
from datetime import timedelta

import pytest
from bs4 import BeautifulSoup
from django.urls import reverse
from django.utils import timezone
from wagtail.models import Page, Site

from apps.core.models import SUBMITTABLE_PAGE_TYPES, ContributionsPage
from apps.factories import ContactPageFactory
from apps.members.models import MembersAreaPage
from apps.mutual_aid.models import MutualAidPage
from apps.mutual_aid.tests.test_areas import add_helpers
from apps.website.models import (
    EventDetailPage,
    GalleryPage,
    NewsletterPage,
    SiteSettings,
)

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("all_functions_on")]


def add(model, **values):
    page = model(title=model.__name__, slug=model.__name__.lower(), **values)
    return Page.objects.get(depth=2).add_child(instance=page)


def part(page, name, **kwargs):
    return page.url + page.reverse_subpage(name, kwargs=kwargs)


def contact_page():
    """Without an address of the club the page has no form."""
    site_settings = SiteSettings.for_site(Site.objects.get(is_default_site=True))
    site_settings.email = "club@example.com"
    site_settings.save()
    return ContactPageFactory().url


def event_registration():
    start = timezone.now() + timedelta(days=30)
    return part(add(EventDetailPage, start_date=start, registration_open=True), "register")


def contact_of_a_helper():
    [helper] = add_helpers(1)
    return part(add(MutualAidPage), "contact_form", pk=helper.pk)


def open_request_for_help():
    add_helpers(1)
    return part(add(MutualAidPage), "ask_for_help")


def contribution(kind):
    return lambda: part(add(ContributionsPage), "submit_page_type", page_type=kind)


VISITOR_FORMS = {
    "sign up": lambda: reverse("account_signup"),
    "log in": lambda: reverse("account_login"),
    "reset password": lambda: reverse("account_reset_password"),
    "contact": contact_page,
    "newsletter": lambda: part(add(NewsletterPage), "subscribe"),
    "leave the newsletter": lambda: part(add(NewsletterPage), "unsubscribe"),
    "register as a guest": event_registration,
    "ask for help": open_request_for_help,
}
MEMBER_FORMS = {
    "profile": lambda: part(add(MembersAreaPage), "profile"),
    "aid": lambda: part(add(MembersAreaPage), "aid"),
    "notifications": lambda: part(add(MembersAreaPage), "notification_prefs"),
    "register": event_registration,
    "contact a helper": contact_of_a_helper,
    "upload photos": lambda: part(add(GalleryPage), "upload_photo"),
    **{f"send {kind}": contribution(kind) for kind in SUBMITTABLE_PAGE_TYPES},
}
STAFF_FORMS = {"check a member": lambda: reverse("website:verify_member")}
# Every field of this form can be empty: there is nothing to refuse.
HELP_ONLY = {"privacy": lambda: part(add(MembersAreaPage), "privacy")}

# Values that the forms refuse, in the fields that can be empty. The time tells the
# newsletter that the request comes from its own page.
WRONG = {
    "has_passenger": "on",
    "aid_radius_km": "far",
    "show_whatsapp_on_aid": "on",
    "digest_frequency": "never",
    "event": "0",
    "form_ts": "1",
}


def soup_of(response):
    assert response.status_code == 200
    return BeautifulSoup(response.content, "html.parser")


def broken(soup):
    """The ids that a field names, and that are not in the page exactly once."""
    ids = Counter(tag["id"] for tag in soup.find_all(id=True))
    return {
        (tag.get("name"), name): ids[name]
        for tag in soup.find_all(attrs={"aria-describedby": True})
        for name in tag["aria-describedby"].split()
        if ids[name] != 1
    }


def sign_in(client, name, active_member, user_factory):
    if name in STAFF_FORMS:
        client.force_login(user_factory(is_staff=True))
    elif name not in VISITOR_FORMS:
        client.force_login(active_member)


@pytest.mark.parametrize("name", [*VISITOR_FORMS, *MEMBER_FORMS, *STAFF_FORMS, *HELP_ONLY])
def test_the_help_of_each_field_can_be_read(client, active_member, user_factory, name):
    address = (VISITOR_FORMS | MEMBER_FORMS | STAFF_FORMS | HELP_ONLY)[name]()
    sign_in(client, name, active_member, user_factory)

    soup = soup_of(client.get(address))

    assert soup.select("form[method=post] [name]:not([type=hidden])")
    assert broken(soup) == {}


def test_the_login_of_a_demo_has_no_missing_help(client, settings):
    settings.DEMO_SITE = True

    assert broken(soup_of(client.get(reverse("account_login")))) == {}


@pytest.mark.parametrize("name", [*VISITOR_FORMS, *MEMBER_FORMS, *STAFF_FORMS])
def test_the_errors_of_each_field_can_be_read(client, active_member, user_factory, name):
    address = (VISITOR_FORMS | MEMBER_FORMS | STAFF_FORMS)[name]()
    sign_in(client, name, active_member, user_factory)

    soup = soup_of(client.post(address, WRONG))

    refused = soup.select("[aria-invalid=true]")
    assert refused
    assert broken(soup) == {}
    for field in refused:
        texts = [soup.find(id=name) for name in field.get("aria-describedby", "").split()]
        errors = [text for text in texts if text["id"].endswith("error")]
        assert errors and all(text.get_text(strip=True) for text in errors), field["name"]
