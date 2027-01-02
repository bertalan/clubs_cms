"""
The HTML emails have the colours of the site, and every text in them can be read.

The tests look at the emails that leave, whoever draws them: each text with its colour and
with what is painted behind it.
"""

import json
import re
from datetime import timedelta
from decimal import Decimal
from pathlib import Path

import pytest
from bs4 import BeautifulSoup, Comment
from django.conf import settings as django_settings
from django.urls import reverse
from django.utils import timezone
from wagtail.models import Site

from apps.core.theming.colour import contrast
from apps.core.theming.resolver import for_settings
from apps.events.signals import send_registration_email
from apps.factories import (
    ClubUserFactory,
    EventPageFactory,
    EventRegistrationFactory,
    NewsletterFactory,
    NewsletterSubscriptionFactory,
)
from apps.notifications.services import create_notification, send_email_notification
from apps.notifications.tasks import send_daily_digest
from apps.website.models import ColorScheme, SiteSettings
from apps.website.services_newsletter import send_newsletter

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("all_functions_on")]

TEMPLATES = Path(django_settings.BASE_DIR) / "templates"
FRAME = "notifications/emails/base.html"
THEMES = ["velocity", "heritage", "terra", "zen", "clubs", "tricolore"]
# Of every lightness, with the middle tones where neither white nor black is comfortable.
CLUB_COLOURS = ["#FFFFFF", "#000000", "#767676", "#FFFF00", "#00A0A0", "#C41E3A"]
LINK = "https://club.example/en/news/"
LETTER = [
    {"type": "heading", "value": "The season starts"},
    {"type": "text", "value": f'<p>Read <a href="{LINK}">the programme</a>.</p><ul><li>One</li></ul>'},
    {"type": "button", "value": {"text": "Sign up", "url": LINK, "style": "primary"}},
    {"type": "button", "value": {"text": "All the rides", "url": LINK, "style": "secondary"}},
    {"type": "divider", "value": None},
    {"type": "quote", "value": {"text": "See you there", "attribution": "Ada"}},
]


@pytest.fixture(autouse=True)
def english(settings):
    settings.MEMBER_EMAIL_LANGUAGE = "en"


@pytest.fixture
def site_look():
    """A function that chooses the theme and the colours of the site."""

    def choose(theme, colours=None, is_dark=False, **fields):
        site_settings = SiteSettings.for_site(Site.objects.get(is_default_site=True))
        site_settings.theme = theme
        site_settings.appearance = "dark" if is_dark else "light"
        if colours is not None:
            site_settings.color_scheme = ColorScheme.objects.create(
                name="Club", is_dark_mode=is_dark, **colours
            )
        for name, value in fields.items():
            setattr(site_settings, name, value)
        site_settings.save()
        return for_settings(site_settings).colours

    return choose


def guest(**fields):
    event = EventPageFactory(title="Winter ride", location_name="Lecco")
    fields = {"user": None, "first_name": "Ada", "email": "ada@example.org"} | fields
    return EventRegistrationFactory(event=event, **fields)


def waits_for_a_transfer():
    return guest(
        payment_provider="bank_transfer",
        payment_status="pending",
        payment_amount=Decimal("20"),
        payment_reference="EVT-1",
        payment_expires_at=timezone.now() + timedelta(days=5),
    )


def send_all():
    """One email of each kind and, for the guests, of each sort."""
    notice = {"notification_type": "news_published", "channels": ["email"]}
    member = ClubUserFactory(digest_frequency="immediate")
    [single] = create_notification(
        title="A new article", body="First line.\nSecond.", url=LINK, recipients=[member], **notice
    )
    send_email_notification(single)

    reader = ClubUserFactory(digest_frequency="daily")
    create_notification(title="With a link", body="Text", url=LINK, recipients=[reader], **notice)
    create_notification(title="Without", body="Text", recipients=[reader], **notice)
    send_daily_digest()

    NewsletterSubscriptionFactory()
    send_newsletter(NewsletterFactory(subject="Spring", body=json.dumps(LETTER)).pk)

    send_registration_email(guest())
    send_registration_email(waits_for_a_transfer())
    send_registration_email(guest(status="waitlist"))
    send_registration_email(guest(), paid_amount=Decimal("20"))


def html_of(message):
    [(html, kind)] = message.alternatives
    assert kind == "text/html"
    return BeautifulSoup(html, "html.parser")


@pytest.fixture
def pages(mailoutbox):
    """A function that sends them all and gives their HTML."""

    def sent():
        send_all()
        assert len(mailoutbox) == 7
        return [html_of(message) for message in mailoutbox]

    return sent


def styles(tag):
    declarations = (one.split(":", 1) for one in tag.get("style", "").split(";") if ":" in one)
    return {name.strip().lower(): value.strip() for name, value in declarations}


def nearest(tag, *names):
    for one in [tag, *tag.parents]:
        found = styles(one)
        for name in names:
            if name in found:
                return found[name]
        if one.name == "a" and "color" in names:
            return None  # an email program paints it in its own blue
    return None


def texts(soup):
    """Every text that is seen, with its colour and what is behind it."""
    for words in soup.body.find_all(string=True):
        if words.strip() and not isinstance(words, Comment):
            yield (
                words.strip(),
                nearest(words.parent, "color"),
                nearest(words.parent, "background-color", "background"),
            )


def hard_to_read(soup):
    return [
        found
        for found in texts(soup)
        if None in found or contrast(found[1].upper(), found[2].upper()) < 4.5
    ]


# ---------------------------------------------------------------------------
# Every theme, whatever colours the club has chosen
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("is_dark", [False, True], ids=["light", "dark"])
@pytest.mark.parametrize("theme", THEMES)
def test_every_text_can_be_read(site_look, pages, theme, is_dark):
    site_look(theme, is_dark=is_dark)

    for soup in pages():
        assert hard_to_read(soup) == []


@pytest.mark.parametrize("theme", ["velocity", "clubs"])
@pytest.mark.parametrize("colour", CLUB_COLOURS)
def test_any_colour_of_the_club_can_be_read(site_look, pages, theme, colour):
    site_look(theme, {"primary": colour, "secondary": colour, "accent": colour})

    for soup in pages():
        assert hard_to_read(soup) == []


@pytest.mark.parametrize("colour", ["#FFFFFF", "#FFFF00", "#0F172A"])
@pytest.mark.parametrize("is_dark", [False, True], ids=["light", "dark"])
def test_a_button_is_not_lost_on_the_paper(site_look, pages, colour, is_dark):
    site_look("velocity", {"primary": colour, "secondary": colour, "accent": colour}, is_dark)

    buttons = [
        link for soup in pages() for link in soup.select("a") if "border" in styles(link)
    ]

    assert len(buttons) == 3
    for button in buttons:
        edge = styles(button)["border"].split()[-1]
        paper = nearest(button.parent, "background-color")
        assert contrast(edge, paper) >= 3


@pytest.mark.parametrize("background", ["#FFFFFF", "#000000", "#777777"])
def test_a_text_like_its_background_becomes_dark_on_white(site_look, pages, background):
    colours = {"surface": background, "surface_alt": background}
    site_look("velocity", colours | {"text_primary": background, "text_muted": background})

    for soup in pages():
        assert hard_to_read(soup) == []
        [words] = soup.select("h1")
        box = nearest(words.find_parent("table"), "background-color")
        assert box.upper() == "#FFFFFF"


def test_backgrounds_that_disagree_become_dark_on_white(site_look, pages):
    site_look("velocity", {"surface": "#000000", "surface_alt": "#FFFFFF"})

    for soup in pages():
        assert hard_to_read(soup) == []


# ---------------------------------------------------------------------------
# The colours are the ones of the site
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("theme", THEMES)
def test_the_header_the_links_and_the_buttons_have_the_colours_of_the_theme(
    site_look, pages, theme
):
    colours = site_look(theme)

    single, digest, letter, *guests = pages()

    for soup in (single, digest, letter, *guests):
        header = nearest(soup.select_one("h1"), "background-color")
        assert header == colours["nav-bg"]
        assert nearest(soup.body, "background-color") == colours["bg"]
    for soup in (single, letter):
        filled = [nearest(link, "background-color") for link in soup.select("a")]
        assert colours["action"] in filled
    link = letter.find("a", string="the programme")
    assert styles(link)["color"] == colours["link"]


def test_the_colours_of_the_club_win(site_look, pages):
    site_look("velocity", {"primary": "#114422"})

    for soup in pages():
        assert nearest(soup.select_one("h1"), "background-color") == "#114422"


@pytest.mark.parametrize(("theme", "is_dark"), [("zen", False), ("clubs", True)])
def test_the_email_says_if_it_is_light_or_dark(site_look, pages, theme, is_dark):
    """Or a program in dark mode guesses, and repaints half of it."""
    site_look(theme, is_dark=is_dark)

    for soup in pages():
        mode = soup.select_one("meta[name=color-scheme]")["content"]
        assert mode == ("dark only" if is_dark else "light only")
        background = nearest(soup.select_one("h1").find_parent("table"), "background-color")
        assert (contrast(background, "#FFFFFF") > contrast(background, "#000000")) is is_dark


# ---------------------------------------------------------------------------
# What an email program shows
# ---------------------------------------------------------------------------


def test_nothing_comes_from_outside_and_the_style_is_inline(site_look, pages):
    site_look("tricolore")

    for soup in pages():
        assert not soup.select("style, link, script, img, svg, [class]")
        assert not re.search(r"url\(|var\(|@import", str(soup))


def test_all_the_html_emails_share_one_frame():
    found = [
        path
        for folder in TEMPLATES.rglob("*")
        if folder.is_dir() and folder.name in ("email", "emails")
        for path in folder.rglob("*.html")
    ]
    names = {str(path.relative_to(TEMPLATES)) for path in found}

    assert FRAME in names and len(names) > 3
    for path in found:
        name = str(path.relative_to(TEMPLATES))
        assert name == FRAME or path.read_text().startswith(f'{{% extends "{FRAME}" %}}'), name


def test_the_plain_text_says_what_it_said(site_look, mailoutbox):
    """The one of the guests is made from the HTML: the frame must add nothing."""
    site_look("heritage")
    registration = guest()

    send_registration_email(registration)

    start = registration.event.start_date
    day = timezone.localtime(start)
    words = " ".join(mailoutbox[0].body.split())
    assert words.startswith(
        "Registration Confirmed Registration Confirmed Your registration for Winter ride "
        "has been confirmed. Event Winter ride Date "
    )
    assert str(day.year) in words
    assert "Location Lecco Status" in words
    assert words.endswith("This is an automatic email. Please do not reply.")


@pytest.mark.parametrize("name", ["newsletter_preview", "newsletter_send"])
def test_the_staff_see_the_colours_of_the_email(site_look, admin_client, settings, name):
    settings.STAFF_TWO_STEP = "optional"
    colours = site_look("clubs", is_dark=True)
    letter = NewsletterFactory(body=json.dumps(LETTER))

    soup = BeautifulSoup(admin_client.get(reverse(name, args=[letter.pk])).content, "html.parser")

    quote = soup.select_one("blockquote")
    assert nearest(quote.parent, "background", "background-color") == colours["surface"]
    assert styles(soup.find("a", string="Sign up"))["background-color"] == colours["action"]


def test_the_letter_on_the_site_stays_on_white_paper(site_look):
    """There the box around it is white in every theme: see base.css."""
    from apps.website.render_email import render_newsletter_body_html

    site_look("clubs", is_dark=True)
    body = render_newsletter_body_html(NewsletterFactory(body=json.dumps(LETTER)))

    paper = f'<html><body><div style="background: #ffffff; color: #333333">{body}</div></body></html>'
    assert hard_to_read(BeautifulSoup(paper, "html.parser")) == []
