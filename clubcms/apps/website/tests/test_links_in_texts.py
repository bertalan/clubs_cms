"""A link that staff write in a text has an underline: not everybody sees its colour."""

import pytest
from bs4 import BeautifulSoup
from django.template.loader import render_to_string
from django.utils.html import escape
from wagtail.models import Site

from apps.core.templatetags.rich_text_tags import mark_links
from apps.core.tests.css_page import rules
from apps.core.tests.test_theme_contrast import MODES, every_theme
from apps.factories import (
    ClubUserFactory,
    ExternalEventFactory,
    FederatedClubFactory,
    FooterFactory,
    NewsletterFactory,
)
from apps.website.models import PaymentSettings, SiteSettings
from apps.website.tests.test_hidden_emails import RICH, every_type_of_page

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("all_functions_on")]

WORDS = {"the rides", "the treasurer"}
LINE = ("text-decoration", "text-decoration-line")


@pytest.fixture
def pages(client):
    """The HTML of a page of each type, with links in every text of the staff."""
    text = RICH.replace("ADDRESS", "ada@club.example")
    club = SiteSettings.for_site(Site.objects.get(is_default_site=True))
    club.footer = FooterFactory(description=text)
    club.save()
    addresses = [page.url for page in every_type_of_page()]
    button = {"text": "Join us", "url": "https://club.example/", "style": "primary"}
    body = [("text", text), ("button", button)]
    letter = NewsletterFactory(status="sent", is_public=True, body=body)
    event = ExternalEventFactory(
        source_club=FederatedClubFactory(), description=text, is_approved=True
    )
    addresses += [
        f"/en/newsletterpage/{letter.pk}/",
        f"/en/federationinfopage/events/{event.source_club.short_code}/{event.pk}/",
    ]
    client.force_login(ClubUserFactory())
    answers = [client.get(address) for address in addresses]
    found = [BeautifulSoup(one.content, "html.parser") for one in answers if one.status_code == 200]
    assert len(found) > 18
    return found


def line_of(link, sheets):
    """What the strongest rule about lines says of it."""
    said = [
        value
        for _, selector, declarations in sheets
        for name, value in declarations.items()
        if name in LINE and selector.match(link)
    ]
    return sorted(said, key=lambda value: "!important" in value)[-1]


@every_theme
def test_it_has_an_underline_in_every_page(slug, pages):
    for mode in MODES:
        sheets = [
            rule
            for rule in rules("base.css", f"themes/{slug}/main.css")
            if any(name in rule[2] for name in LINE)
        ]
        for soup in pages:
            soup.html["class"] = ["dark-mode"] if mode == "dark" else []
            links = [link for link in soup("a") if link.text in WORDS]
            assert links, soup.title
            for state in (None, "data-hover", "data-focus"):
                for link in links:
                    if state:
                        link[state] = ""
                    around = " ".join(link.find_parent(class_=True)["class"])
                    assert "underline" in line_of(link, sheets), (mode, state, around)
                    if state:
                        del link[state]


def test_menus_cards_and_buttons_are_not_links_of_a_text(pages):
    for soup in pages:
        # The button of a letter says by itself that it has no line, as it does in the email.
        marked = soup.select(".text-link:not([style*='text-decoration: none'])")
        assert {link.text for link in marked} == WORDS, soup.title


def test_the_instructions_for_the_bank_transfer_open_a_page_of_the_site():
    home = Site.objects.get(is_default_site=True).root_page
    text = f'<p>See <a linktype="page" id="{home.pk}">the rules</a></p>'

    html = render_to_string(
        "events/includes/bank_transfer_details.html",
        {"payment_settings": PaymentSettings(bank_transfer_instructions=text)},
    )

    (link,) = BeautifulSoup(html, "html.parser").select("a.text-link")
    assert link["href"] == home.url


@pytest.mark.parametrize(
    "html",
    [
        "<p>No links, and an <abbr>A</abbr></p>",
        '<a href="/en/" class="btn">Join</a>',
        "<a class='twitter' href='https://social.example/'>A post</a>",
        escape('<a href="/en/">Only the code</a>'),
    ],
)
def test_what_has_its_own_look_keeps_it(html):
    assert mark_links(html) == html


def test_the_other_links_get_a_name_for_the_stylesheets():
    html = '<p><a href="/en/">One</a> and <a id="two"\nhref="/it/">two</a></p>'

    assert mark_links(html) == (
        '<p><a class="text-link" href="/en/">One</a> and '
        '<a class="text-link" id="two"\nhref="/it/">two</a></p>'
    )
