"""The public pages show an email address to people, and not to the programs that collect them."""

import base64
import re
from datetime import timedelta
from pathlib import Path

import pytest
from bs4 import BeautifulSoup
from django.conf import settings as django_settings
from django.db.models import CharField, EmailField, TextField, URLField
from django.template import Context, Template
from django.urls import reverse
from django.utils import timezone
from wagtail.blocks import CharBlock, ListBlock, RichTextBlock, StructBlock, TextBlock
from wagtail.fields import RichTextField, StreamField
from wagtail.images.blocks import ImageChooserBlock
from wagtail.models import Page, Site, get_page_models
from wagtail.rich_text import RichText

from apps.core.models import ContributionPage
from apps.core.tests.css_page import Page as StyledPage
from apps.core.tests.test_theme_contrast import every_theme
from apps.factories import (
    ClubUserFactory,
    ContactPageFactory,
    FooterFactory,
    ImageFactory,
    NewsletterFactory,
    NewsletterSubscriptionFactory,
    PrivacyPageFactory,
)
from apps.website.models import (
    EventDetailPage,
    HomePage,
    PartnerPage,
    SaleConditionsPage,
    SiteSettings,
)
from apps.website.services_newsletter import send_newsletter

pytestmark = pytest.mark.django_db

DOMAIN = "hidden.example"
# What a page needs besides its title.
NEEDED = {
    ContributionPage: {"contribution_type": "story"},
    EventDetailPage: {"start_date": timezone.now() + timedelta(days=9)},
}
RICH = (
    '<p>Write to <a href="mailto:ADDRESS">the treasurer</a>, or to ADDRESS. '
    'See <a href="https://club.example/rides/">the rides</a>.</p>'
)
# Made by Wagtail, or a place of the site, or a name that only the code reads.
NOT_A_TEXT = {"slug", "url_path", "path", "translation_key", "live_revision", "draft_title"}


@pytest.fixture
def club(all_functions_on):
    """A club that has written every address it can."""
    club = SiteSettings.for_site(Site.objects.get(is_default_site=True))
    club.footer = FooterFactory(email=f"footer@{DOMAIN}")
    for field in SiteSettings._meta.get_fields():
        if isinstance(field, EmailField):
            setattr(club, field.name, f"{field.name}@{DOMAIN}")
    club.description = club.pwa_description = f"Write to description@{DOMAIN}"
    club.save()
    return club


def emails_of(soup):
    links = soup.select("a[data-email]")
    return [base64.b64decode(link["data-email"]).decode() for link in links]


def soup_of(client, address):
    response = client.get(address)
    assert response.status_code == 200, address
    return BeautifulSoup(response.content, "html.parser")


def block_with_an_address(block, address):
    if isinstance(block, RichTextBlock):
        return RichText(RICH.replace("ADDRESS", address))
    if isinstance(block, (CharBlock, TextBlock)):
        return f"Ask {address}"
    if isinstance(block, ListBlock):
        return [block_with_an_address(block.child_block, address)]
    if isinstance(block, StructBlock):
        return {
            name: block_with_an_address(child, address)
            for name, child in block.child_blocks.items()
            if name != "icon"
        }
    return ImageFactory() if isinstance(block, ImageChooserBlock) else block.get_default()


def texts_with_an_address(model):
    """What staff can write in the texts of a page, each with an address of its own."""
    values = {}
    for field in model._meta.get_fields():
        if field.name in NOT_A_TEXT or field.name in NEEDED.get(model, {}) or field.auto_created:
            continue
        address = f"{model.__name__}-{field.name}@{DOMAIN}"
        if isinstance(field, EmailField):
            values[field.name] = f"{model.__name__.lower()}@{DOMAIN}"
        elif isinstance(field, RichTextField):
            values[field.name] = RICH.replace("ADDRESS", address)
        elif isinstance(field, StreamField):
            values[field.name] = [
                (name, block_with_an_address(block, f"{model.__name__}-{name}@{DOMAIN}"))
                for name, block in field.stream_block.child_blocks.items()
            ]
        elif isinstance(field, (CharField, TextField)) and not field.choices:
            if (field.max_length or 999) > len(address) and not isinstance(field, URLField):
                values[field.name] = address
    return values


def every_type_of_page():
    """One page of each type, with an address in each field for one and in each text."""
    home = HomePage(slug="club", **texts_with_an_address(HomePage))
    Page.objects.get(depth=1).add_child(instance=home)
    Site.objects.update(root_page=home)
    Site.clear_site_root_paths_cache()
    pages = [home]
    for model in get_page_models():
        if model in (Page, HomePage):
            continue
        name = model.__name__
        values = {"slug": name.lower(), **texts_with_an_address(model), **NEEDED.get(model, {})}
        pages.append(home.add_child(instance=model(**values)))
    return pages


def test_no_public_page_has_an_address_in_clear(client, club, settings):
    settings.DEMO_SITE, settings.DEMO_CONTACT = True, f"demo@{DOMAIN}"
    addresses = [page.url for page in every_type_of_page()]
    addresses += ["/en/event-that-is-not-there/", "/robots.txt", "/sitemap.xml", "/manifest.json"]
    addresses += ["/en/feed/rss/", "/en/feed/events/rss/", "/en/searchpage/?q=treasurer"]
    addresses += [f"/en/eventdetailpage/{name}/" for name in ("register", "ics")]
    addresses += [reverse(name) for name in ("account_login", "account_signup", "demo_privacy")]

    found, opened, leaks = set(), [], []
    for address in addresses:
        response = client.get(address)
        text = response.content.decode()
        leaks += [(address, leak) for leak in re.findall(rf".{{0,70}}(?:{DOMAIN}|mailto:)", text)]
        if response.status_code == 200:
            opened.append(address)
        if "html" in response["Content-Type"]:
            found |= set(emails_of(BeautifulSoup(text, "html.parser")))

    assert not leaks, "\n".join(f"{address} {leak.strip()}" for address, leak in leaks)
    # The test has really seen them, and the one that only receives is not there at all.
    names = {address.partition("@")[0] for address in found}
    assert {name for name in names if "-" not in name} == {
        "footer", "email", "certified_email", "partnerpage", "placepage", "presspage", "demo",
    }
    assert {"NewsPage-intro", "AboutPage-rich_text", "AboutPage-quote", "PlacePage-description"} < names
    assert len(opened) > 20


def test_a_letter_has_its_addresses_in_the_email_and_not_on_its_page(client, club, mailoutbox):
    every_type_of_page()
    NewsletterSubscriptionFactory()
    address = f"ada@{DOMAIN}"
    button = {"text": "Write to us", "url": f"mailto:{address}", "style": "primary"}
    letter = NewsletterFactory(
        subject=f"Write to {address}", is_public=True,
        body=[
            ("heading", f"Ask {address}"),
            ("text", RichText(RICH.replace("ADDRESS", address))),
            ("button", button),
            ("quote", {"text": f"Ask {address}", "attribution": address}),
        ],
    )

    send_newsletter(letter.pk)
    pages = [client.get(f"/en/newsletterpage/{path}") for path in ("", f"{letter.pk}/")]

    for page in pages:
        assert page.status_code == 200
        assert not re.search(rf".{{0,70}}(?:{DOMAIN}|mailto:)", page.content.decode())
    assert "ada [at] hidden [dot] example" in pages[0].content.decode()
    shown = BeautifulSoup(pages[1].content, "html.parser").select_one(".newsletter-detail__body")
    assert set(emails_of(shown)) == {address}
    # The email is the letter of the club: whoever reads it is subscribed.
    (email,) = mailoutbox
    html = email.alternatives[0][0]
    assert email.subject == f"Write to {address}"
    assert email.body.count(address) >= 4 and html.count(f'"mailto:{address}"') == 2
    assert "data-email" not in html and "class=" not in html.partition("<body")[2]
    # A button of the letter has its look on the page too.
    (sent,) = [link for link in BeautifulSoup(html, "html.parser")("a") if link.text == "Write to us"]
    (on_page,) = [link for link in shown("a") if link.text == "Write to us"]
    assert "inline-block" in sent["style"] and "inline-block" in on_page["style"]


def test_what_staff_saved_does_not_change(client, club):
    body = RICH.replace("ADDRESS", f"ada@{DOMAIN}")
    page = PrivacyPageFactory(body=[("rich_text", RichText(body))])

    client.get(page.url)

    page.refresh_from_db()
    assert page.body[0].value.source == body


def test_only_pages_for_people_with_an_account_write_an_address_in_their_code():
    """They are behind a sign-in. Everything else uses the tag hidden_email."""
    folders = [Path(django_settings.BASE_DIR) / "templates"]
    folders += (Path(django_settings.BASE_DIR) / "apps").glob("*/templates")
    found = {
        str(path.relative_to(folder))
        for folder in folders
        for path in folder.rglob("*.html")
        if re.search(r"mailto:|itemprop=\"email\"", path.read_text())
    }

    assert found == {
        "account/card.html",
        "mutual_aid/aid_request.html",
        "mutual_aid/helper_card.html",
    }


# -- The link ---------------------------------------------------------------------


def rendered(rf, source, **context):
    request = rf.get("/en/")
    html = Template("{% load hidden_email_tags %}" + source).render(
        Context({"request": request, **context})
    )
    return BeautifulSoup(html, "html.parser")


def test_it_is_a_link_with_a_name_and_says_what_changes(rf):
    contact = ContactPageFactory()

    soup = rendered(rf, "{% hidden_email address %}", address="ada@club.example")

    link = soup.a
    assert link.text == "Show the email"
    assert link["href"] == f"{contact.url}#contact-form"
    assert base64.b64decode(link["data-email"]).decode() == "ada@club.example"
    assert soup.select_one("[aria-live=polite] a") is link


def test_without_a_contact_page_the_address_is_spelled_for_who_has_no_javascript(rf):
    soup = rendered(rf, "{% hidden_email address %}", address="ada@club.example")

    assert soup.noscript.text.strip() == "ada [at] club [dot] example"


def test_an_address_that_only_receives_is_never_spelled(rf):
    soup = rendered(rf, "{% hidden_email 'ada@club.example' message='Hello' %}")

    assert soup.noscript is None
    assert soup.a["data-body"] == "Hello"


def test_a_letter_that_is_not_english_survives(rf):
    soup = rendered(rf, "{% hidden_email address %}", address="josé@club.example")

    assert base64.b64decode(soup.a["data-email"]).decode() == "josé@club.example"


def test_a_contact_page_that_the_visitor_cannot_open_is_not_offered(rf):
    ContactPageFactory().unpublish()

    assert rendered(rf, "{% hidden_email 'ada@club.example' %}").a["href"] == "#"


# -- The pages --------------------------------------------------------------------


def test_the_contact_page_tells_its_two_addresses_apart(client, club):
    SiteSettings.objects.update(footer=None)
    page = ContactPageFactory()

    links = soup_of(client, page.url).select("main a[data-email]")

    assert [link.text for link in links] == ["Show the email", "Show the certified email"]
    assert soup_of(client, page.url).find(id="contact-form")


@every_theme
def test_it_does_not_look_like_the_text_around_it(slug, client, club):
    """"Show the email" does not say by itself that it is a link, as an address does."""
    body = RICH.replace("ADDRESS", f"ada@{DOMAIN}") + f'<p>Or <a class="btn" href="mailto:b@{DOMAIN}">B</a></p>'
    page = ContactPageFactory(intro=body)
    styled = StyledPage(slug, "light", client.get(page.url).text)

    links = styled.soup.select("main a[data-email], footer a[data-email]")

    assert len(links) == 6
    for link in links:
        underlined = "underline" in (styled.property(link, "text-decoration") or "")
        assert underlined is not ("btn" in link.get("class", [])), link


def test_who_has_no_javascript_can_still_write_from_the_privacy_page(client, club):
    privacy = PrivacyPageFactory()
    assert "email [at] hidden [dot] example" in soup_of(client, privacy.url).main.noscript.text

    contact = ContactPageFactory()

    link = soup_of(client, privacy.url).select_one("main address a[data-email]")
    address, _hash, place = link["href"].partition("#")
    assert address == contact.url
    assert soup_of(client, address).find(id=place).form


def test_the_script_is_a_file_of_the_site(client):
    """A content security policy can refuse the scripts written in the page."""
    soup = soup_of(client, ContactPageFactory().url)

    assert soup.select_one("script[src*='js/hidden-email'][defer]")
    assert not [link for link in soup.select("a[data-email]") if link.has_attr("onclick")]


def test_who_has_an_account_still_sees_the_addresses_of_the_others(client):
    """A page with a sign-in is for people: see mutual_aid/helper_card.html."""
    partner = PartnerPage(title="Garage", slug="garage", email=f"garage@{DOMAIN}")
    Page.objects.get(depth=2).add_child(instance=partner)
    client.force_login(ClubUserFactory())

    assert emails_of(soup_of(client, partner.url)) == [f"garage@{DOMAIN}"]
