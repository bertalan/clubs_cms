"""Every page that shows the price of a product shows its real duration."""

import re
from html import unescape

import pytest
from wagtail.models import Page

from apps.factories import ProductFactory
from apps.members.models import MembersAreaPage, MembershipRequest
from apps.website.models import MembershipPlansPage

pytestmark = pytest.mark.django_db


def prices(html):
    """The text of each price on the page, without tags and extra spaces."""
    found = re.findall(r'class="[\w-]*[_-]price[^>]*>(.*?)</(?:div|span)>', html, re.S)
    return [" ".join(unescape(re.sub(r"<[^>]+>", " ", text)).split()) for text in found]


@pytest.fixture(params=["plans", "card", "card, owned", "form", "list", "detail"])
def product_page(request, client, user_factory):
    """A function that returns the page with the price of the given product."""

    def get(product):
        home = Page.objects.filter(depth=2).first()
        if request.param == "plans":
            page = MembershipPlansPage(title="Plans", slug="plans")
            return client.get(home.add_child(instance=page).url)
        area = home.add_child(instance=MembersAreaPage(title="Members", slug="area"))
        member = user_factory(card_number="CARD-1")
        client.force_login(member)
        if request.param == "card, owned":
            member.products.add(product)
            product.is_active = False
            product.save()
        if request.param.startswith("card"):
            return client.get(area.url + "card/")
        if request.param == "form":
            path = area.reverse_subpage("membership_request", args=[product.pk])
            return client.get(area.url + path)
        asked = MembershipRequest.objects.create(user=member, product=product)
        name, args = ("membership_requests", []) if request.param == "list" else ("request_detail", [asked.pk])
        return client.get(area.url + area.reverse_subpage(name, args=args))

    return get


@pytest.mark.parametrize(
    "days, duration",
    [(365, "year"), (366, "366 days"), (180, "180 days"), (1, "1 day"), (730, "2 years")],
)
def test_price_shows_the_duration_of_the_product(product_page, days, duration):
    product = ProductFactory(validity_days=days, price="40.00")

    response = product_page(product)

    assert response.status_code == 200
    assert prices(response.content.decode()) == [f"€40.00 / {duration}"]
    assert "euros per year" not in response.content.decode()
