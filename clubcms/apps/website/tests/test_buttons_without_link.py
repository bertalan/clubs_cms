"""A button with a text and no link is not on the page: whoever saves it in the panel is told."""

import pytest
from bs4 import BeautifulSoup
from django.contrib.messages import get_messages
from django.urls import reverse
from wagtail import hooks
from wagtail.fields import StreamField
from wagtail.models import Page
from wagtail.test.utils.form_data import querydict_from_html

from apps.factories import ClubUserFactory, ContactPageFactory
from apps.federation.models import FederationInfoPage
from apps.website.blocks import content, hero
from apps.website.links import buttons_without_link
from apps.website.models import HomePage
from apps.website.wagtail_hooks import say_which_buttons_have_no_link

pytestmark = pytest.mark.django_db
SEEN_BY_NOBODY = "no link"


@pytest.fixture
def home():
    HomePage.objects.all().delete()
    root = Page.get_first_root_node()
    return root.add_child(instance=HomePage(title="Home", slug="buttons-home"))


@pytest.fixture
def staff(client, settings):
    settings.STAFF_TWO_STEP = "optional"
    client.force_login(ClubUserFactory(is_staff=True, is_superuser=True))
    return client


def save(client, page, values, headers=None):
    """What the editor of the panel sends; returns the answer and the warnings in it."""
    url = reverse("wagtailadmin_pages:edit", args=[page.pk])
    form = querydict_from_html(client.get(url).content.decode(), form_id="page-edit-form")
    for field in page._meta.get_fields():
        if isinstance(field, StreamField):
            form[f"{field.name}-count"] = "0"
    for name, value in values.items():
        form[name] = value
    answer = client.post(url, form, headers=headers)
    found = [m for m in get_messages(answer.wsgi_request) if m.level_tag == "warning"]
    warnings = [BeautifulSoup(str(m), "html.parser").get_text() for m in found]
    return answer, warnings


@pytest.mark.parametrize("action", [{}, {"action-publish": "1"}], ids=["draft", "publish"])
def test_the_panel_says_which_buttons_nobody_sees_and_saves_the_page(staff, home, action):
    values = {
        "primary_cta_text": "Next <b>events</b>",
        "secondary_cta_text": "Join us",
        "secondary_cta_url": "/membership/",
    }

    answer, warnings = save(staff, home, values | action)

    assert answer.status_code == 302
    home.refresh_from_db()
    assert home.get_latest_revision_as_object().primary_cta_text == "Next <b>events</b>"
    [warning] = warnings
    assert SEEN_BY_NOBODY in warning
    assert "Next <b>events</b>" in warning and "Join us" not in warning
    # Both ways out, and the text is not read as HTML
    assert "page" in warning and "address" in warning and "text" in warning
    shown = BeautifulSoup(staff.get(answer.url).content, "html.parser")
    [message] = [m for m in shown.select(".messages li") if SEEN_BY_NOBODY in m.get_text()]
    assert "Next <b>events</b>" in message.get_text() and not message.select("b")


def test_nothing_is_said_when_every_button_has_a_link_or_no_text(staff, home):
    values = {
        "primary_cta_text": "Home",
        "primary_cta_link": str(home.pk),
        "secondary_cta_text": "",
    }

    answer, warnings = save(staff, home, values)

    assert answer.status_code == 302
    assert warnings == []


def test_the_automatic_save_leaves_no_message_for_later(staff, home):
    values = {"primary_cta_text": "Next events"}

    answer, warnings = save(staff, home, values, headers={"accept": "application/json"})

    assert answer.json()["success"]
    assert warnings == []


def test_a_new_page_says_it_too():
    for moment in ("after_create_page", "after_edit_page"):
        assert say_which_buttons_have_no_link in hooks.get_hooks(moment)


def button(text, **link):
    return {"cta_text": text, **link}


def test_the_buttons_in_the_blocks_count_too(home):
    home.body = [
        ("rich_text", "<p>Hello</p>"),
        ("cta", {"title": "T", "button_text": "First"}),
        ("cta", {"title": "T", "button_text": "With an address", "button_url": "/join/"}),
        ("cta", {"title": "T", "button_text": "With a page", "button_link": home}),
        ("hero_banner", {"title": "T", "secondary_cta_text": "Second"}),
        ("hero_slider", {"slides": [button("Third"), button("With an anchor", cta_url="#list")]}),
        ("hero_video", button("Fourth")),
        ("pricing_table", {"plans": [button("Fifth"), button("")]}),
        # "Read more" is there from the start, and a card needs no link
        ("cards_grid", {"cards": [{"title": "T", "link_text": "Read more"}]}),
    ]
    home.body = HomePage._meta.get_field("body").to_python(
        HomePage._meta.get_field("body").get_prep_value(home.body)
    )

    assert buttons_without_link(home) == ["First", "Second", "Third", "Fourth", "Fifth"]


def test_the_box_of_the_contacts(home):
    page = ContactPageFactory.build(membership_cta_text="Join us")
    assert buttons_without_link(page) == ["Join us"]

    page.membership_cta_url = "/membership/"
    assert buttons_without_link(page) == []


def test_a_button_that_the_program_links_has_no_field_for_it(home):
    assert buttons_without_link(FederationInfoPage(title="F", cta_text="Partner events")) == []


@pytest.mark.parametrize(
    "block, name",
    [
        (content.CTABlock, "button_text"),
        (content.PricingPlanBlock, "cta_text"),
        (hero.HeroBannerBlock, "cta_text"),
    ],
    ids=["cta", "plan", "banner"],
)
def test_the_text_of_a_button_can_be_emptied(block, name):
    assert block().child_blocks[name].clean("") == ""


def test_a_plan_without_a_text_has_no_empty_link(rf):
    block = content.PricingTableBlock()
    plan = {"name": "A", "price": "1", "features": [], "cta_text": "", "cta_url": "/a/"}
    value = {"title": "T", "plans": [plan]}

    html = block.render(block.to_python(value), context={"request": rf.get("/")})

    assert "block-pricing__cta" not in html
