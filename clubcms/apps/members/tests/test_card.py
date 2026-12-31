"""
Membership card images: generated in memory, served only to their owner.

The card shows personal data, so nothing may end up under MEDIA_ROOT, which the
web server exposes without a login.
"""

import re
from datetime import date, timedelta
from io import BytesIO

import pytest
import qrcode
from bs4 import BeautifulSoup
from django.test import RequestFactory
from django.urls import reverse
from django.utils import timezone, translation
from PIL import Image
from reportlab.pdfgen.canvas import Canvas
from wagtail.models import Page, Site

from apps.members.card.content import card_content
from apps.members.models import MembersAreaPage, MembershipRequest
from apps.members.utils import build_vcard
from apps.website.models import SiteSettings

pytestmark = pytest.mark.django_db

IMAGE_VIEWS = ["account:card_qr", "account:card_barcode"]
CARD_VIEWS = [*IMAGE_VIEWS, "account:card_pdf"]


@pytest.fixture(autouse=True)
def media_root(settings, tmp_path):
    settings.MEDIA_ROOT = tmp_path
    return tmp_path


@pytest.fixture()
def member(user_factory):
    return user_factory(
        first_name="Ada",
        last_name="Rossi",
        email="ada@example.com",
        phone="+39 055 111",
        mobile="+39 333 222",
        address="Via Roma 1",
        city="Firenze",
        card_number="2026-0001",
        membership_expiry=date(2027, 1, 31),
    )


@pytest.fixture()
def club_name():
    site_settings = SiteSettings.for_site(Site.objects.get(is_default_site=True))
    site_settings.site_name = "Riders of Testville"
    site_settings.save()
    return site_settings.site_name


@pytest.fixture()
def card_url():
    home = Page.objects.filter(depth=2).first()
    area = home.add_child(instance=MembersAreaPage(title="Members", slug="members"))
    return area.url + "card/"


@pytest.fixture()
def encoded(monkeypatch):
    """Every text written into a QR code, whoever draws it."""
    texts = []
    original = qrcode.QRCode.add_data

    def spy(self, data, *args, **kwargs):
        texts.append(str(data))
        return original(self, data, *args, **kwargs)

    monkeypatch.setattr(qrcode.QRCode, "add_data", spy)
    return texts


def files_in(folder):
    return [path for path in folder.rglob("*") if path.is_file()]


def body(response):
    return b"".join(response) if response.streaming else response.content


def test_saving_a_member_writes_no_file(member, media_root):
    member.first_name = "Grace"
    member.save()

    assert files_in(media_root) == []


def test_assigning_a_card_number_writes_no_file(user_factory, media_root):
    user = user_factory(membership_date=date(2026, 1, 1))

    assert user.card_number == "AQR-2026-0001"
    assert files_in(media_root) == []


@pytest.mark.parametrize("view", IMAGE_VIEWS)
def test_image_views_return_a_png_without_writing_files(
    client, member, media_root, view
):
    client.force_login(member)

    response = client.get(reverse(view))

    assert response.status_code == 200
    assert response["Content-Type"] == "image/png"
    assert Image.open(BytesIO(body(response))).format == "PNG"
    assert files_in(media_root) == []


@pytest.mark.parametrize("view", CARD_VIEWS)
def test_card_responses_are_never_stored(client, member, view):
    client.force_login(member)

    cache_control = client.get(reverse(view))["Cache-Control"]

    assert "no-store" in cache_control
    assert "private" in cache_control


@pytest.mark.parametrize("view", CARD_VIEWS)
def test_card_views_require_login(client, view):
    response = client.get(reverse(view))

    assert response.status_code == 302
    assert "login" in response["Location"]


@pytest.mark.parametrize("view", CARD_VIEWS)
def test_no_card_number_gives_404(client, user_factory, view):
    client.force_login(user_factory())

    assert client.get(reverse(view)).status_code == 404


def test_card_number_not_valid_for_a_barcode_gives_404(client, user_factory):
    client.force_login(user_factory(card_number="N° 12"))

    assert client.get(reverse("account:card_barcode")).status_code == 404


@pytest.mark.parametrize("view", ["account:card_qr", "account:card_pdf"])
def test_qr_holds_only_the_data_printed_on_the_card(
    client, member, club_name, encoded, view
):
    client.force_login(member)

    assert client.get(reverse(view)).status_code == 200

    [text] = encoded
    assert text.split("\n") == [
        "BEGIN:VCARD",
        "VERSION:3.0",
        "FN:Ada Rossi",
        "N:Rossi;Ada;;;",
        f"ORG:{club_name}",
        "NOTE:Card 2026-0001",
        "X-EXPIRY:2027-01-31",
        "END:VCARD",
    ]


@pytest.mark.parametrize(
    ("display_name", "shown"), [("Night Rider", "Night Rider"), ("", "2026-0001")]
)
def test_card_without_a_real_name_never_shows_the_username(
    client, member, encoded, monkeypatch, display_name, shown
):
    printed = []
    monkeypatch.setattr(
        Canvas, "drawString", lambda self, x, y, text, *a, **kw: printed.append(text)
    )
    member.first_name = member.last_name = ""
    member.display_name = display_name
    member.save()
    client.force_login(member)

    assert client.get(reverse("account:card_pdf")).status_code == 200

    assert shown in printed
    assert f"FN:{shown}" in encoded[0].split("\n")
    assert member.username not in " ".join([*printed, *encoded])


def test_vcard_values_cannot_add_lines(user_factory):
    user = user_factory(first_name="Ada\nTEL:1", last_name="Ro;ssi, B")

    lines = build_vcard(user, "Club; Name").split("\n")

    assert "FN:Ada TEL:1 Ro\\;ssi\\, B" in lines
    assert "N:Ro\\;ssi\\, B;Ada TEL:1;;;" in lines
    assert "ORG:Club\\; Name" in lines
    assert not [line for line in lines if line.startswith("TEL")]


def test_card_page_uses_the_protected_urls(client, member, club_name, card_url):
    client.force_login(member)

    html = client.get(card_url).content.decode()

    assert f'src="{reverse("account:card_qr")}"' in html
    assert f'src="{reverse("account:card_barcode")}"' in html
    assert "/media/members/" not in html
    assert f'<span class="membership-card__logo">{club_name}</span>' in html


def test_card_page_writes_no_file(client, member, card_url, media_root):
    client.force_login(member)

    assert client.get(card_url).status_code == 200
    assert files_in(media_root) == []


def test_card_page_omits_a_barcode_that_cannot_be_drawn(
    client, user_factory, card_url
):
    client.force_login(user_factory(card_number="N° 12"))

    html = client.get(card_url).content.decode()

    assert "N° 12" in html
    assert reverse("account:card_qr") in html
    assert reverse("account:card_barcode") not in html


# ---------------------------------------------------------------------------
# The page is the accessible alternative of the PDF
# ---------------------------------------------------------------------------

LANGUAGES = ["en", "it", "de", "fr", "es"]


@pytest.fixture()
def club(club_name):
    site_settings = SiteSettings.for_site(Site.objects.get(is_default_site=True))
    site_settings.phone = "+39 035 123 4567"
    site_settings.email = "info@example.com"
    site_settings.address = "Via Borgo Palazzo 22\n24121 Bergamo (BG)\nItaly"
    site_settings.save()
    return site_settings


def opened(client, member, card_url):
    client.force_login(member)
    html = client.get(card_url).content.decode()
    return BeautifulSoup(html, "html.parser").select_one("section.page-card")


def said(tag):
    return " ".join(tag.get_text(" ").split())


@pytest.mark.parametrize(
    "state",
    [
        {"membership_expiry": timezone.localdate() + timedelta(days=30)},
        {"membership_date": date(2019, 1, 15)},
        {"membership_expiry": date(2020, 1, 1)},
        {"membership_expiry": None},
        {"card_status": "suspended"},
        {"first_name": "", "last_name": "", "display_name": "Night Rider"},
    ],
    ids=["valid", "since", "expired", "no date", "suspended", "no name"],
)
def test_the_page_says_everything_that_the_pdf_says(
    client, member, club, card_url, state
):
    for name, value in state.items():
        setattr(member, name, value)
    member.save()

    page = opened(client, member, card_url)
    with translation.override("en"):
        content = card_content(member, club)

    everything = [
        content.name,
        content.validity.warning,
        content.validity.label,
        content.validity.value,
        content.club,
        content.number,
        content.member_since,
        *content.address,
        *content.contacts,
        "Scan with a phone to read name, club and card number.",
        "Card number for barcode readers",
    ]
    text = said(page)
    assert not [words for words in everything if words not in text]


def test_a_card_that_is_not_valid_says_it_before_the_date(
    client, member, club, card_url
):
    member.membership_expiry = date(2020, 1, 1)
    member.save()

    text = said(opened(client, member, card_url).select_one(".membership-card"))

    assert "Expired" in text
    assert text.index("Expired") < text.index("1 Jan 2020")


def test_every_value_of_the_card_has_a_label_that_people_see(
    client, member, club, card_url
):
    member.membership_date = date(2019, 1, 15)
    member.save()

    card = opened(client, member, card_url).select_one(".membership-card")

    pairs = {said(dt): said(dt.find_next_sibling("dd")) for dt in card.select("dl dt")}
    assert pairs == {
        "Valid until": "31 Jan 2027",
        "Card number": "2026-0001",
        "Member since": "15 Jan 2019",
    }
    # A label that only some screen readers say, on tags that may not have one.
    assert not card.select("p[aria-label], span[aria-label], div[aria-label]")


def test_the_codes_of_the_page_can_be_scanned_and_promise_no_check(
    client, member, club, card_url
):
    card = opened(client, member, card_url).select_one(".membership-card")

    qr, bars = card.select("img")
    # Three dots of the screen for each module of the QR code.
    assert int(qr["width"]) >= 200
    # The width follows the number: a fixed one makes the bars too thin for a screen.
    assert "width" not in bars.attrs
    assert "expiry date" in qr["alt"]
    assert not re.search("verif", said(card) + qr["alt"] + bars["alt"], re.IGNORECASE)


WITH_EXPIRY = "QR code with the name, the club, the card number and the expiry date"
WITHOUT_EXPIRY = "QR code with the name, the club and the card number"


@pytest.mark.parametrize(
    "expiry, text", [(date(2027, 1, 31), WITH_EXPIRY), (None, WITHOUT_EXPIRY)]
)
def test_the_text_of_the_qr_code_names_only_what_it_holds(
    client, member, club, card_url, encoded, expiry, text
):
    member.membership_expiry = expiry
    member.save()

    qr = opened(client, member, card_url).select_one(".membership-card img")
    with translation.override("en"):
        content = card_content(member, club)

    assert qr["alt"] == content.qr_text == text
    client.get(qr["src"])
    assert ("2027-01-31" in encoded[-1]) is bool(expiry)


def test_the_card_has_its_place_in_the_breadcrumb(client, member, card_url):
    client.force_login(member)
    area = card_url.removesuffix("card/")

    trails = {}
    for url in (card_url, f"{area}profile/"):
        soup = BeautifulSoup(client.get(url).content, "html.parser")
        trails[url] = [
            (
                item.select_one("[itemprop=name]").get_text(strip=True),
                (item.select_one("a") or {}).get("href"),
                item.select_one("meta")["content"],
                item.get("aria-current"),
            )
            for item in soup.select(".breadcrumbs__item")
        ]

    assert trails[card_url] == [
        ("Home", "/", "1", None),
        ("Members", area, "2", None),
        ("Membership Card", None, "3", "page"),
    ]
    assert trails[f"{area}profile/"] == [
        ("Home", "/", "1", None),
        ("Members", None, "2", "page"),
    ]


@pytest.mark.parametrize("language", LANGUAGES)
def test_spoken_names_contain_the_words_on_the_screen(
    client, member, club, product_factory, language
):
    """Who speaks to the computer says what is written on the button."""
    product = product_factory(name="Standard")
    for status in ("pending", "approved", "rejected"):
        MembershipRequest.objects.create(
            user=member,
            product=product,
            status=status,
            processed_at=timezone.now(),
            admin_notes="Too many cats",
        )
    client.force_login(member)
    request = RequestFactory().get("/")
    request.user = member
    request.site = Site.objects.get(is_default_site=True)
    area = Page.objects.filter(depth=2).first()
    area = area.add_child(instance=MembersAreaPage(title="Members", slug="members"))
    with translation.override(language):
        html = area.card_view(request).render().content.decode()

    controls = BeautifulSoup(html, "html.parser").select(
        ".page-card a[aria-label], .page-card button[aria-label]"
    )
    assert len(controls) >= 5
    for control in controls:
        assert said(control).casefold() in control["aria-label"].casefold()


def test_the_link_to_the_pdf_says_what_it_is(client, member, club, card_url):
    page = opened(client, member, card_url)

    link = page.select_one(f'a[href="{reverse("account:card_pdf")}"]')
    note = page.select_one(f"#{link['aria-describedby']}")
    assert "same" in said(note)
