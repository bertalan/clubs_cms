"""
The PDF of the membership card: what it says, how it is laid out, who can read it.

The tests look at what is drawn, whoever draws it: every text with its place, size
and colour, and the areas and codes behind and around it.
"""

import re
from dataclasses import dataclass, field
from datetime import date, timedelta
from io import BytesIO
from pathlib import Path
from xml.etree import ElementTree

import barcode
import pytest
import qrcode
from django.core.files.base import ContentFile
from django.core.files.uploadedfile import SimpleUploadedFile
from django.urls import reverse
from django.utils import timezone, translation
from django.utils.formats import date_format
from PIL import Image as Picture
from PIL import ImageDraw
from reportlab.lib.colors import toColor
from reportlab.lib.units import mm
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfgen.canvas import Canvas
from reportlab.pdfgen.pathobject import PDFPathObject
from reportlab.pdfgen.textobject import PDFTextObject
from wagtail.images import get_image_model
from wagtail.models import Site

from apps.core.theming.colour import contrast
from apps.members.utils import build_vcard
from apps.website.models import ColorScheme, SiteSettings

pytestmark = pytest.mark.django_db

WIDTH, HEIGHT = 85.6 * mm, 53.98 * mm
LANGUAGES = ["en", "it", "de", "fr", "es"]
THEMES = ["velocity", "heritage", "terra", "zen", "clubs", "tricolore"]
# Of every hue and lightness, with the middle tones where neither white nor black
# text is comfortable.
CLUB_COLOURS = [
    "#FFFFFF", "#000000", "#767676", "#808080", "#FF0000", "#FFFF00",
    "#00A0A0", "#7C3AED", "#F59E0B", "#C41E3A", "#8FBC8F", "#1D4ED8",
]  # fmt: skip


# ---------------------------------------------------------------------------
# What is on the paper
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Box:
    left: float
    bottom: float
    right: float
    top: float

    def overlaps(self, other):
        return (
            self.left < other.right
            and other.left < self.right
            and self.bottom < other.top
            and other.bottom < self.top
        )

    def contains(self, other, slack=0.01):
        return (
            self.left <= other.left + slack
            and self.right >= other.right - slack
            and self.bottom <= other.bottom + slack
            and self.top >= other.top - slack
        )


@dataclass(frozen=True)
class Text:
    page: int
    words: str
    font: str
    size: float
    colour: str
    box: Box
    background: str


@dataclass
class Printed:
    """Everything drawn on the card, in the order in which it was drawn."""

    texts: list = field(default_factory=list)
    areas: list = field(default_factory=list)
    modules: dict = field(default_factory=lambda: {1: [], 2: []})
    pictures: list = field(default_factory=list)
    pdf: bytes = b""

    @property
    def words(self):
        return " ".join(text.words for text in self.texts)

    def page(self, number):
        return [text for text in self.texts if text.page == number]

    def background(self, page, box):
        colours = [c for p, area, c in self.areas if p == page and area.contains(box)]
        return colours[-1] if colours else "#ffffff"


def hex_of(colour):
    return "#" + toColor(colour).hexval()[2:]


def line_box(text, font, size, x, y):
    """
    The space of a line: its letters, and enough air to read it.

    A tenth of the size more than the letters. Closer than that, the parts below one
    line touch the capitals of the next one.
    """
    width = pdfmetrics.stringWidth(text, font, size)
    return Box(x, y - 0.25 * size, x + width, y + 0.85 * size)


@pytest.fixture()
def printed(monkeypatch):
    paper = Printed()

    def text(self, words="", _original=PDFTextObject.textLine):
        canvas = self._canvas
        if words.strip():
            size = self._fontsize
            box = line_box(words.rstrip(), self._fontname, size, self._x0, self._y0)
            page = canvas.getPageNumber()
            paper.texts.append(
                Text(
                    page,
                    words.rstrip(),
                    self._fontname,
                    size,
                    hex_of(canvas._fillColorObj),
                    box,
                    paper.background(page, box),
                )
            )
        return _original(self, words)

    def area(original):
        def draw(self, x, y, width, height, *args, **kwargs):
            colour = hex_of(self._fillColorObj)
            box = Box(x, y, x + width, y + height)
            paper.areas.append((self.getPageNumber(), box, colour))
            return original(self, x, y, width, height, *args, **kwargs)

        return draw

    def path(self, shape, *args, _original=Canvas.drawPath, **kwargs):
        colour = hex_of(self._fillColorObj)
        page = self.getPageNumber()
        paper.modules[page] += [(colour, box) for box in getattr(shape, "boxes", [])]
        return _original(self, shape, *args, **kwargs)

    def module(self, x, y, width, height, _original=PDFPathObject.rect):
        self.boxes = getattr(self, "boxes", [])
        self.boxes.append(Box(x, y, x + width, y + height))
        return _original(self, x, y, width, height)

    def picture(self, image, x, y, width, height, _original=Canvas.drawImage, **kwargs):
        box = Box(x, y, x + width, y + height)
        paper.pictures.append((self.getPageNumber(), box))
        return _original(self, image, x, y, width, height, **kwargs)

    monkeypatch.setattr(PDFTextObject, "textLine", text)
    monkeypatch.setattr(Canvas, "rect", area(Canvas.rect))
    monkeypatch.setattr(Canvas, "roundRect", area(Canvas.roundRect))
    monkeypatch.setattr(Canvas, "drawPath", path)
    monkeypatch.setattr(PDFPathObject, "rect", module)
    monkeypatch.setattr(Canvas, "drawImage", picture)
    return paper


@pytest.fixture()
def site_settings():
    return SiteSettings.for_site(Site.objects.get(is_default_site=True))


@pytest.fixture()
def draw(client, printed, user_factory, site_settings, settings, tmp_path):
    """Download the card of a member of a club, as in the browser."""
    settings.MEDIA_ROOT = tmp_path

    def download(language="en", club=None, **member):
        values = {
            "first_name": "Ada",
            "last_name": "Rossi",
            "card_number": "AQR-2024-001",
            "membership_date": date(2019, 1, 15),
            "membership_expiry": date(2099, 12, 31),
        }
        user = user_factory(**values | member)
        defaults = {
            "site_name": "Riders of Testville",
            "phone": "+39 035 123 4567",
            "email": "info@example.com",
            "address": "Via Borgo Palazzo 22\n24121 Bergamo (BG)\nItaly",
        }
        for name, value in (defaults | (club or {})).items():
            setattr(site_settings, name, value)
        site_settings.save()
        client.force_login(user)
        with translation.override(language):
            address = reverse("account:card_pdf")
        response = client.get(address)
        assert response.status_code == 200
        assert response["Content-Type"] == "application/pdf"
        printed.pdf = b"".join(response)
        return printed

    return download


# ---------------------------------------------------------------------------
# Layout
# ---------------------------------------------------------------------------

LONG_NAME = {
    "first_name": "Maximiliane Alexandra",
    "last_name": "Freifrau von Hohenberg-Schwarzenfeld zu Lichtenstein",
}
FOUR_LINES = (
    "Sportzentrum Nord, Gebäude 14\nVia Borgo Palazzo 22\n24121 Bergamo (BG)\nItaly"
)
CASES = {
    "usual": ({}, {}),
    "long club name": (
        {"site_name": "Associazione Motociclistica Dilettantistica Aquile Rosse BG"},
        {},
    ),
    "everything long": (
        {
            "site_name": "Associazione Sportiva Dilettantistica Motoclub Aquile di Bergamo",
            "address": FOUR_LINES,
            "phone": "+39 035 123 4567",
            "email": "segreteria.nazionale@associazione-motociclistica-aquile.example.org",
        },
        LONG_NAME | {"card_number": "MITGLIED-2026-000000123456789-ABCDEFGHIJKLMNOPQRST"},
    ),
    "address of a novel": ({"address": "\n".join([FOUR_LINES] * 4)}, {}),
    "one word": (
        {"site_name": "Motorradfreundevereinigungsgesellschaft" * 3},
        {"first_name": "", "last_name": "Wolfeschlegelsteinhausenbergerdorff" * 3},
    ),
    "no contacts": ({"phone": "", "email": "", "address": ""}, {}),
    "only a phone": ({"email": "", "address": ""}, {}),
    "no dates": ({}, {"membership_date": None, "membership_expiry": None}),
    "expired": ({"address": FOUR_LINES}, LONG_NAME | {"membership_expiry": date(2020, 9, 30)}),
    "no barcode": ({}, {"card_number": "N° 12"}),
}  # fmt: skip


@pytest.fixture(params=CASES)
def case(request):
    return CASES[request.param]


@pytest.mark.parametrize("language", LANGUAGES)
def test_no_text_touches_another_one_or_leaves_the_card(draw, case, language):
    club, member = case
    paper = draw(language, club, **member)
    page = Box(0, 0, WIDTH, HEIGHT)

    for number in (1, 2):
        texts = paper.page(number)
        assert texts
        for text in texts:
            assert page.contains(text.box), text
            for other in texts:
                assert other is text or not text.box.overlaps(other.box), (text, other)


@pytest.mark.parametrize("language", LANGUAGES)
def test_every_text_can_be_read_on_paper(draw, case, language):
    club, member = case
    paper = draw(language, club, **member)

    small = {text.words: text.size for text in paper.texts if text.size < 6}
    assert not small


def test_the_usual_card_has_no_text_under_seven_points(draw):
    paper = draw("de", {"address": FOUR_LINES})

    assert min(text.size for text in paper.texts) >= 7


def test_a_long_name_wraps_and_stays_whole(draw):
    paper = draw("de", **LONG_NAME)

    lines = [text for text in paper.page(1) if text.size == paper.texts[0].size]
    assert " ".join(line.words for line in lines) == " ".join(LONG_NAME.values())


@pytest.mark.parametrize("expiry", [date(2099, 12, 31), date(2020, 1, 1)])
def test_the_member_and_the_club_are_never_cut_if_smaller_letters_are_enough(
    draw, expiry
):
    club, _ = CASES["everything long"]
    paper = draw(
        "de", club | {"logo": logo("#C41E3A")}, **LONG_NAME, membership_expiry=expiry
    )

    for words in (*LONG_NAME.values(), club["site_name"]):
        assert words in " ".join(text.words for text in paper.page(1))


def test_a_long_address_keeps_the_contacts_whole(draw):
    club, _ = CASES["everything long"]
    paper = draw("de", club)

    back = "".join(text.words for text in paper.page(2))
    assert club["email"] in back
    assert club["phone"] in back


def test_what_does_not_fit_ends_with_an_ellipsis(draw):
    club = "Motorradfreundevereinigungsgesellschaft " * 5

    paper = draw("en", {"site_name": club.strip()})

    assert [text for text in paper.page(1) if text.words.endswith("…")]


# ---------------------------------------------------------------------------
# Colours
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("dark", [False, True])
@pytest.mark.parametrize("theme", THEMES)
@pytest.mark.parametrize("expiry", [date(2099, 12, 31), date(2020, 1, 1)])
def test_every_theme_is_readable(draw, theme, dark, expiry):
    scheme = ColorScheme.objects.create(
        name="Dark", primary="", secondary="", accent="", is_dark_mode=dark
    )
    paper = draw(
        "it", {"theme": theme, "color_scheme": scheme}, membership_expiry=expiry
    )

    assert readable_texts(paper)


@pytest.mark.parametrize("theme", ["velocity", "clubs"])
@pytest.mark.parametrize("colour", CLUB_COLOURS)
def test_any_colour_of_the_club_is_readable(draw, theme, colour):
    scheme = ColorScheme.objects.create(
        name="Club", primary=colour, secondary=colour, accent=colour
    )
    paper = draw("it", {"theme": theme, "color_scheme": scheme})

    assert colour.lower() in {area[2] for area in paper.areas}
    assert readable_texts(paper)


def readable_texts(paper):
    for text in paper.texts:
        ratio = contrast(text.colour, text.background)
        assert ratio >= 4.5, (text, ratio)
    # The colour of the club decides only for the texts written on it.
    on_paper = [t for t in paper.texts if t.background == "#ffffff"]
    assert min(contrast(text.colour, text.background) for text in on_paper) >= 7
    return True


def test_the_card_takes_the_colour_of_the_theme(draw):
    paper = draw("en", {"theme": "tricolore"})

    assert "#08813e" in {area[2] for area in paper.areas}


# ---------------------------------------------------------------------------
# What it says
# ---------------------------------------------------------------------------


def position(paper, words):
    [found] = [i for i, text in enumerate(paper.texts) if words in text.words]
    return found


def test_the_front_says_who_until_when_which_club_and_number(draw):
    paper = draw("en")

    expected = ["Ada Rossi", "Valid until", "31 Dec 2099", "Riders of Testville", "AQR-2024-001"]  # fmt: skip
    places = [position(paper, words) for words in expected]
    assert places == sorted(places)
    assert {paper.texts[place].page for place in places} == {1}
    tops = [paper.texts[place].box.top for place in places]
    assert tops == sorted(tops, reverse=True)


def test_the_name_and_the_validity_are_the_largest_texts(draw):
    paper = draw("en")

    sizes = {text.words: text.size for text in paper.texts}
    name, expiry = sizes.pop("Ada Rossi"), sizes.pop("31 Dec 2099")
    assert name >= expiry > max(sizes.values())


@pytest.mark.parametrize("language", LANGUAGES)
def test_dates_follow_the_language(draw, language):
    paper = draw(language)

    with translation.override(language):
        expiry = date_format(date(2099, 12, 31))
    assert expiry in paper.words
    assert "31/12/2099" not in paper.words


def test_nothing_is_said_twice(draw):
    paper = draw("en")

    for words in ("Riders of Testville", "AQR-2024-001", "+39 035 123 4567", "info@example.com"):  # fmt: skip
        assert paper.words.count(words) == 1


@pytest.mark.parametrize(
    ("member", "said"),
    [
        ({"membership_expiry": date(2020, 1, 1)}, ["Expired", "Valid until 1 Jan 2020"]),
        ({"membership_expiry": None}, ["Not valid", "The expiry date is missing"]),
        ({"card_status": "suspended"}, ["Suspended", "This card is not valid"]),
        ({"card_status": "terminated"}, ["Terminated", "This card is not valid"]),
    ],
)  # fmt: skip
def test_a_card_that_is_not_valid_says_it_in_words(draw, member, said):
    paper = draw("en", **member)

    front = [text.words for text in paper.page(1)]
    assert [words for words in said if words in front] == said
    assert "Valid until" not in front
    # Not only in words: the first one stands on a colour of its own.
    [warning] = [text for text in paper.page(1) if text.words == said[0]]
    assert warning.background != "#ffffff"


def test_the_last_day_is_still_valid(draw):
    today = timezone.localdate()

    assert "Expired" not in draw("en", membership_expiry=today).words


def test_the_day_after_is_not_valid(draw):
    yesterday = timezone.localdate() - timedelta(days=1)

    assert "Expired" in draw("en", membership_expiry=yesterday).words


def test_what_is_missing_leaves_no_label(draw):
    paper = draw("en", {"phone": "", "email": "", "address": ""}, membership_date=None)

    assert "Member since" not in paper.words
    assert "Club contacts" not in paper.words
    assert "None" not in paper.words
    assert not [text for text in paper.texts if text.words in ("-", "–", "—")]


def test_the_country_is_written_in_the_language_of_the_card(draw):
    assert "Italien" in draw("de").words


def test_the_address_keeps_what_the_club_wrote(draw):
    words = draw("de", {"address": "Italy Street 1\nItaly Village"}).words

    assert "Italy Street 1" in words
    assert "Italy Village" in words


def test_the_card_has_no_personal_data_beyond_name_number_and_dates(draw):
    private = {
        "email": "ada.private@example.net",
        "phone": "+39 055 111999",
        "mobile": "+39 333 222888",
        "address": "Via Segreta 1",
        "city": "Firenze",
        "card_status": "suspended",
        "card_status_reason": "Unpaid fine",
    }
    paper = draw("en", username="ada_secret", **private)

    everything = paper.words + paper.pdf.decode("latin-1")
    for value in [*private.values(), "ada_secret"]:
        if value != "suspended":
            assert str(value) not in everything


# ---------------------------------------------------------------------------
# Codes
# ---------------------------------------------------------------------------


def runs(modules):
    """The boxes of the QR code and of the barcode: the bars are much taller."""
    bars = [box for box in modules if box.top - box.bottom > 6 * mm]
    return [box for box in modules if box not in bars], bars


def outline(boxes):
    return Box(
        min(box.left for box in boxes),
        min(box.bottom for box in boxes),
        max(box.right for box in boxes),
        max(box.top for box in boxes),
    )


def test_the_codes_are_dark_on_white_with_a_free_margin(draw):
    paper = draw("de", {"theme": "clubs", "address": FOUR_LINES})
    dots, bars = runs([box for _, box in paper.modules[2]])
    module = min(box.top - box.bottom for box in dots)
    line = min(box.right - box.left for box in bars)
    dots, bars = outline(dots), outline(bars)
    quiet = [
        Box(*(e + s * 4 * module for e, s in zip((dots.left, dots.bottom, dots.right, dots.top), (-1, -1, 1, 1), strict=True))),
        Box(bars.left - 10 * line, bars.bottom, bars.right + 10 * line, bars.top),
    ]  # fmt: skip

    assert {colour for colour, _ in paper.modules[2]} == {"#000000"}
    # What readers of codes and phones need on paper.
    assert module >= 0.33 * mm
    assert line >= 0.25 * mm
    page = Box(0, 0, WIDTH, HEIGHT)
    for area in quiet:
        assert page.contains(area)
        assert paper.background(2, area) == "#ffffff"
        assert not [text for text in paper.page(2) if text.box.overlaps(area)]
        assert not [
            colour
            for number, box, colour in paper.areas
            if number == 2 and colour != "#ffffff" and box.overlaps(area)
        ]


def test_the_qr_code_can_be_decoded(draw, site_settings):
    paper = draw("en")
    dots, _ = runs([box for _, box in paper.modules[2]])
    frame, module = outline(dots), min(box.top - box.bottom for box in dots)
    size = round((frame.right - frame.left) / module)

    def dark(row, column):
        x = frame.left + (column + 0.5) * module
        y = frame.top - (row + 0.5) * module
        return any(b.left < x < b.right and b.bottom < y < b.top for b in dots)

    drawn = [[dark(row, column) for column in range(size)] for row in range(size)]

    from django.contrib.auth import get_user_model

    member = get_user_model().objects.get(card_number="AQR-2024-001")
    expected = qrcode.QRCode(
        error_correction=qrcode.constants.ERROR_CORRECT_M, border=0
    )
    expected.add_data(build_vcard(member, "Riders of Testville"))
    assert drawn == expected.get_matrix()


def test_the_barcode_holds_the_card_number(draw):
    paper = draw("en")
    _, bars = runs([box for _, box in paper.modules[2]])
    [pattern] = barcode.get("code128", "AQR-2024-001").build()
    frame = outline(bars)
    line = (frame.right - frame.left) / len(pattern)

    drawn = "".join(
        "1" if any(box.left < x < box.right for box in bars) else "0"
        for x in (frame.left + (index + 0.5) * line for index in range(len(pattern)))
    )

    assert drawn == pattern


def test_each_code_has_a_label_and_promises_no_check(draw):
    paper = draw("en")

    back = " ".join(text.words for text in paper.page(2))
    assert "Scan with a phone to read name, club and card number." in back
    assert "Card number for barcode readers" in back
    assert not re.search("verif|valid|check", back, re.IGNORECASE)


@pytest.mark.parametrize("number", ["N° 12", "A" * 50])
def test_a_number_that_cannot_be_a_barcode_leaves_it_out(draw, number):
    paper = draw("en", card_number=number)

    _, bars = runs([box for _, box in paper.modules[2]])
    assert not bars
    assert "barcode" not in paper.words
    assert "Scan with a phone" in paper.words


# ---------------------------------------------------------------------------
# Logo
# ---------------------------------------------------------------------------


def logo(colour, background=None, mode="RGBA"):
    picture = Picture.new(mode, (300, 200), background)
    ImageDraw.Draw(picture).ellipse((50, 0, 250, 199), fill=colour)
    buffer = BytesIO()
    picture.save(buffer, format="PNG")
    return get_image_model().objects.create(
        title="Logo", file=ContentFile(buffer.getvalue(), "logo.png")
    )


def test_a_readable_logo_is_on_the_front(draw):
    paper = draw("en", {"logo": logo("#C41E3A")})

    [(page, box)] = paper.pictures
    assert page == 1
    assert Box(0, 0, WIDTH, HEIGHT).contains(box)
    assert paper.background(1, box) == "#ffffff"
    assert not [text for text in paper.page(1) if text.box.overlaps(box)]
    # The circle keeps its shape, and the empty margins of the picture are gone.
    assert box.right - box.left == pytest.approx(box.top - box.bottom, rel=0.02)


def test_a_white_logo_gives_way_to_the_other_one(draw):
    assert draw("en", {"logo": logo("#FFFFFF"), "logo_dark": logo("#111111")}).pictures


@pytest.mark.parametrize("colour", ["#FFFFFF", "#FFFFCC"])
def test_a_logo_that_cannot_be_seen_on_white_is_left_out(draw, colour):
    assert not draw("en", {"logo": logo(colour)}).pictures


def test_a_logo_without_its_file_does_not_stop_the_card(draw):
    lost = logo("#C41E3A")
    Path(lost.file.path).unlink()

    paper = draw("en", {"logo": lost})

    assert not paper.pictures
    assert "Ada Rossi" in paper.words


@pytest.mark.parametrize("case", ["everything long", "expired"])
def test_a_logo_leaves_room_for_the_texts(draw, case):
    club, member = CASES[case]
    paper = draw("de", club | {"logo": logo("#C41E3A")}, **member)

    [(_, box)] = paper.pictures
    assert not [text for text in paper.page(1) if text.box.overlaps(box)]


# ---------------------------------------------------------------------------
# Accessibility of the file
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("language", LANGUAGES)
def test_the_file_declares_its_language_and_title(draw, language):
    pdf = draw(language).pdf

    assert f"/Lang ({language})".encode() in pdf
    assert b"/DisplayDocTitle true" in pdf


def test_the_title_says_whose_card_it_is(draw):
    pdf = draw("en").pdf

    assert b"/Title (Membership card of Ada Rossi, Riders of Testville)" in pdf
    assert b"/Author (Riders of Testville)" in pdf
    assert b"/Subject (Digital membership card)" in pdf


def test_viewers_print_the_card_in_its_real_size(draw):
    pdf = draw("en").pdf

    assert b"/PrintScaling /None" in pdf
    [width, height] = map(
        float, re.search(rb"/MediaBox \[ 0 0 (\S+) (\S+) \]", pdf).groups()
    )
    assert (width, height) == (
        pytest.approx(WIDTH, abs=0.01),
        pytest.approx(HEIGHT, abs=0.01),
    )


def test_every_font_is_in_the_file(draw):
    pdf = draw("en").pdf

    fonts = re.findall(rb"/BaseFont /(\S+)", pdf)
    assert fonts
    assert all(b"SourceSans3" in font for font in fonts)
    assert pdf.count(b"/FontFile2") == pdf.count(b"/Type /FontDescriptor") > 0
    assert pdf.count(b"/ToUnicode") == len(fonts)


@pytest.mark.parametrize(
    "name", ["Łukasz Żółć", "Ștefan Țăranu", "Đorđe Šćepanović", "Γιώργος Παπάς", "Юлія Їжак"]
)  # fmt: skip
def test_names_of_other_languages_are_written_as_they_are(draw, name):
    first, last = name.split()
    paper = draw("en", first_name=first, last_name=last)

    assert paper.texts[0].words == name
    face = pdfmetrics.getFont(paper.texts[0].font).face
    assert all(ord(letter) in face.charToGlyph for letter in name)


def test_letters_that_the_font_does_not_have_become_latin(draw):
    paper = draw(
        "en", {"site_name": "Riders 🏍 Testville"}, first_name="伟", last_name="Rossi"
    )

    assert paper.texts[0].words == "Wei Rossi"
    assert "Riders Testville" in paper.words


def test_accents_typed_as_two_characters_become_one(draw):
    paper = draw("en", first_name="Andre\u0301", last_name="S\u0326erban")

    assert paper.texts[0].words == "André Șerban"


def objects(pdf):
    """The objects of the file by number. ReportLab writes the dictionaries in clear."""
    found = re.findall(rb"(?ms)^(\d+) 0 obj\s(.*?)endobj", pdf)
    return {int(number): body for number, body in found}


def elements(pdf):
    """Kind, alternative text and page of each element, in the order of reading."""
    everything = objects(pdf)
    [root] = [body for body in everything.values() if b"/Type /StructTreeRoot" in body]

    def children(body):
        kids = re.search(rb"/K \[(.*?)\]", body, re.DOTALL)
        return [int(n) for n in re.findall(rb"(\d+) 0 R", kids[1])] if kids else []

    def walk(number):
        body = everything[number]
        kind = re.search(rb"/S /(\w+)", body)[1].decode()
        alt = re.search(rb"/Alt \((.*?)(?<!\\)\)", body, re.DOTALL)
        yield kind, alt[1].decode("latin-1") if alt else ""
        for child in children(body):
            yield from walk(child)

    [document] = children(root)
    return list(walk(document))


def test_the_file_is_tagged_in_the_order_of_reading(draw):
    pdf = draw("en").pdf

    assert re.search(rb"/MarkInfo.*?/Marked true", pdf, re.DOTALL)
    assert pdf.count(b"/Tabs /S") == 2
    assert [kind for kind, _ in elements(pdf)] == [
        "Document",
        "H1", "P", "P", "P", "P",
        "Figure", "P", "Figure", "P",
        "H2", "P", "P", "P",
    ]  # fmt: skip


def test_a_label_and_its_value_are_two_words_for_who_listens(draw, monkeypatch):
    spoken = []
    original = Canvas.drawString

    def listen(self, x, y, words, *args, **kwargs):
        spoken.append(words)
        return original(self, x, y, words, *args, **kwargs)

    monkeypatch.setattr(Canvas, "drawString", listen)
    draw("en", **LONG_NAME)
    said = "".join(spoken)

    assert "Valid until 31 Dec 2099" in said
    assert "Membership card no. AQR-2024-001" in said
    assert "Member since 15 Jan 2019" in said
    assert " ".join(LONG_NAME.values()) in said
    assert "Via Borgo Palazzo 22 24121 Bergamo (BG) Italy" in said


def test_the_file_declares_the_standard_of_accessible_documents(draw):
    """Checked with veraPDF 1.30 too, which is not among the tools of the project."""
    pdf = draw("en", {"site_name": "Riders & <Friends>"}).pdf

    [xml] = re.findall(rb"(?s)<x:xmpmeta.*?</x:xmpmeta>", pdf)
    metadata = ElementTree.fromstring(xml)
    said = [node.text for node in metadata.iter() if node.text and node.text.strip()]
    assert said == ["Membership card of Ada Rossi, Riders & <Friends>", "Riders & <Friends>", "en", "1"]  # fmt: skip


@pytest.mark.parametrize(
    "expiry, qr",
    [
        (date(2099, 12, 31), "the name, the club, the card number and the expiry date"),
        (None, "the name, the club and the card number"),
    ],
)
def test_the_codes_have_a_text_alternative(draw, expiry, qr):
    pdf = draw("en", membership_expiry=expiry).pdf
    alternatives = [alt for kind, alt in elements(pdf) if kind == "Figure"]

    assert alternatives == [f"QR code with {qr}", "Barcode with the card number"]


def test_the_panel_says_which_logo_the_card_shows(admin_client, site_settings):
    address = reverse(
        "wagtailsettings:edit", args=["website", "sitesettings", site_settings.site_id]
    )

    text = " ".join(admin_client.get(address).text.split())

    assert "first of the two logos that can be read on white. Use a PNG or a JPEG." in text


def test_the_panel_takes_no_svg(admin_client):
    """An SVG has no pixels to draw on the card."""
    svg = b'<svg xmlns="http://www.w3.org/2000/svg" width="9" height="9"></svg>'
    file = SimpleUploadedFile("logo.svg", svg, content_type="image/svg+xml")

    answer = admin_client.post(reverse("wagtailimages:add"), {"title": "Logo", "file": file})

    assert "Not a supported image format" in answer.text
    assert not get_image_model().objects.filter(title="Logo").exists()


def test_everything_drawn_is_tagged_or_marked_as_decoration(draw, monkeypatch):
    """Nothing is drawn outside of a tag, and no tag is inside another one."""
    monkeypatch.setattr("reportlab.rl_config.pageCompression", 0)
    pdf = draw("en", {"logo": logo("#C41E3A")}).pdf

    pages = [
        body
        for body in re.findall(rb"(?s)stream\n(.*?)endstream", pdf)
        if b" Tf" in body
    ]
    assert len(pages) == 2
    for page in pages:
        depth = 0
        for line in page.decode("latin-1").split("\n"):
            depth += len(re.findall(r"\bB[DM]C\b", line)) - len(
                re.findall(r"\bEMC\b", line)
            )
            assert depth in (0, 1)
            if re.search(r"\) Tj|(^| )re( |$)|\bDo\b|(^| )f\*?( |$)", line):
                assert depth == 1, line
        assert depth == 0
