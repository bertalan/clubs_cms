"""
Membership card images: generated in memory, served only to their owner.

The card shows personal data, so nothing may end up under MEDIA_ROOT, which the
web server exposes without a login.
"""

from datetime import date
from io import BytesIO

import pytest
import qrcode
from django.urls import reverse
from PIL import Image
from reportlab.pdfgen.canvas import Canvas
from wagtail.models import Page, Site

from apps.members.models import MembersAreaPage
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
        birth_date=date(1980, 5, 17),
        fiscal_code="RSSDAA80E57D612X",
        document_number="AX1234567",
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
