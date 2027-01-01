"""After its last day, a partnership is not in the list of the partners or on the home page."""

from datetime import UTC, datetime, timedelta

import pytest
from django.template import Context, Template
from django.test import RequestFactory
from django.utils import timezone
from wagtail.models import Page

from apps.website.models import PartnerIndexPage, PartnerPage

pytestmark = pytest.mark.django_db


@pytest.fixture
def partners():
    today = timezone.localdate()
    index = Page.objects.get(depth=2).add_child(
        instance=PartnerIndexPage(title="Partners", slug="ep-partners")
    )
    for title, end in {
        "Always": None,
        "Last day": today,
        "Expired": today - timedelta(days=1),
    }.items():
        index.add_child(instance=PartnerPage(title=title, partnership_end=end))
    return index


def titles_on_home():
    template = Template(
        "{% load website_tags %}{% homepage_partners as partners %}"
        "{% for partner in partners %}{{ partner.title }},{% endfor %}"
    )
    shown = template.render(Context({"request": RequestFactory().get("/")}))
    return {title for title in shown.split(",") if title}


def test_the_list_has_no_expired_partner(client, partners):
    shown = client.get(partners.url).context["partner_items"]

    assert {partner.title for partner in shown} == {"Always", "Last day"}


@pytest.mark.parametrize("flag", ["show_on_homepage", "is_featured", None])
def test_the_home_page_has_no_expired_partner(partners, flag):
    if flag:
        PartnerPage.objects.update(**{flag: True})

    assert titles_on_home() == {"Always", "Last day"}


def test_the_page_of_an_expired_partner_still_opens(client, partners):
    expired = PartnerPage.objects.get(title="Expired")

    assert client.get(expired.url).status_code == 200
    assert not expired.is_active


def test_the_day_is_the_one_of_the_club(monkeypatch, partners):
    """At half past midnight in Italy it is still yesterday in UTC."""
    expired = PartnerPage.objects.get(title="Expired")
    last = expired.partnership_end
    half_past_midnight = datetime(last.year, last.month, last.day, 22, 30, tzinfo=UTC)
    if timezone.localtime(half_past_midnight).date() == last:  # winter time
        half_past_midnight += timedelta(hours=1)
    monkeypatch.setattr(timezone, "now", lambda: half_past_midnight)

    assert not expired.is_active
