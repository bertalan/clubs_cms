"""
The two sides of the card.

The front is for people: who, until when, which club, which number. The back is for
machines and for who needs the club: the codes, the address and the contacts. Every
height comes from the measure of a text, from the top down on the paper and from the
bottom up on the band, so that no text can meet another one.
"""

from dataclasses import dataclass
from io import BytesIO

from django.utils.translation import get_language
from django.utils.translation import gettext as _
from reportlab.lib.colors import HexColor
from reportlab.lib.units import mm
from reportlab.lib.utils import ImageReader

from apps.core.theming.colour import NEAR_BLACK, WHITE, text_on

from .content import CardContent, card_content
from .logo import readable_logo
from .tagging import TaggedCanvas
from .text import BASELINE, BOLD, REGULAR, fit, register_fonts

# A credit card, ISO/IEC 7810 ID-1.
WIDTH, HEIGHT = 85.6 * mm, 53.98 * mm
MARGIN = 6 * mm
INNER = WIDTH - 2 * MARGIN
GAP = 5 * mm

# The accent of the theme: a line between the band and the paper.
STRIPE = 0.9 * mm
BAND_PADDING = 3.3 * mm
BACK_BAND = 2.6 * mm

LOGO = (22 * mm, 12 * mm)

QR_SIZE = 24 * mm
BARCODE_HEIGHT = 8 * mm
# The width of the thinnest bar. Below the first, common readers fail.
BAR_MINIMUM, BAR_LARGEST = 0.19 * mm, 0.45 * mm

# Sizes in points: the one we want, and the smallest one that stays readable.
NAME = {"size": 17, "minimum": 10}
VALIDITY = {"size": 15, "minimum": 9}
# When a member and a club both have a long name, the club makes room.
CLUB_SIZES = (11.5, 10, 9, 8)
VALUE = {"size": 10, "minimum": 7}
LABEL = {"size": 7.5, "minimum": 6.5}
CONTACT = {"size": 8, "minimum": 6}
COMFORTABLE = 7

# On white: 7.6 to 1 and 7.9 to 1.
MUTED = "#4B5563"
WARNING = "#A31515"


@dataclass(frozen=True)
class Palette:
    """The colours of the theme, or of the club. The rest of the card is paper."""

    band: str
    stripe: str

    @property
    def on_band(self):
        return text_on(self.band)


def card_pdf(user, site_settings, theme) -> BytesIO:
    """The card of a member, in the language of the request."""
    content = card_content(user, site_settings)
    palette = Palette(band=theme.colours["brand"], stripe=theme.colours["accent"])
    register_fonts()
    buffer = BytesIO()
    canvas = TaggedCanvas(
        buffer,
        pagesize=(WIDTH, HEIGHT),
        language=get_language(),
        initialFontName=REGULAR,
    )
    _describe(canvas, content)
    _front(canvas, content, palette, readable_logo(site_settings))
    canvas.showPage()
    _back(canvas, content, palette)
    canvas.showPage()
    canvas.save()
    buffer.seek(0)
    return buffer


def _describe(canvas, content: CardContent):
    words = {"name": content.name, "club": content.club}
    canvas.setTitle(_("Membership card of %(name)s, %(club)s") % words)
    canvas.setAuthor(content.club)
    canvas.setSubject(_("Digital membership card"))
    canvas.setCreator("ClubCMS")
    canvas.setViewerPreference("DisplayDocTitle", "true")
    # A printer that fits the page to the sheet makes a card of another size.
    canvas.setViewerPreference("PrintScaling", "None")


# ---------------------------------------------------------------------------
# Front
# ---------------------------------------------------------------------------


def _front(canvas, content, palette, logo):
    logo = _Logo(logo) if logo else None
    validity = _Validity(content.validity, INNER - (logo.width + GAP if logo else 0))
    block = max(validity.height, logo.height if logo else 0)
    top = HEIGHT - 5 * mm
    for size in CLUB_SIZES:
        band = _Band(content, size)
        floor = band.height + STRIPE + 3.8 * mm
        name = fit(
            content.name, BOLD, INNER, top - 1.4 * mm - block - floor, lines=2, **NAME
        )
        if not name.is_cut:
            break

    with canvas.decoration():
        _paint(canvas, palette.band, 0, 0, WIDTH, band.height)
        _paint(canvas, palette.stripe, 0, band.height, WIDTH, STRIPE)
        if logo:
            logo.draw(canvas, floor)
    with canvas.tag("H1"):
        _write(canvas, name, MARGIN, top, NEAR_BLACK)
    validity.draw(canvas, floor + validity.height)
    band.draw(canvas, palette.on_band)


class _Logo:
    """On the right, beside the validity. The name of the club says the same in words."""

    def __init__(self, picture):
        scale = min(LOGO[0] / picture.width, LOGO[1] / picture.height)
        self.picture = ImageReader(picture)
        self.width, self.height = picture.width * scale, picture.height * scale

    def draw(self, canvas, bottom):
        x = WIDTH - MARGIN - self.width
        canvas.drawImage(self.picture, x, bottom, self.width, self.height)


class _Validity:
    """The date in large letters, or a warning on a colour of its own."""

    PILL = 1.6 * mm

    def __init__(self, validity, width):
        self.warning = self.label = None
        if validity.warning:
            self.warning = _one_line(
                validity.warning, BOLD, width - 2 * self.PILL, VALIDITY
            )
            text = f"{validity.label} {validity.value}".strip()
            self.value = _one_line(text, REGULAR, width, VALUE)
        else:
            self.label = _one_line(validity.label, REGULAR, width, LABEL)
            self.value = _one_line(validity.value, BOLD, width, VALIDITY)
        self.height = (self.warning or self.label).height + self.value.height
        self.height += 1 * mm if self.warning else 0

    def draw(self, canvas, top):
        if self.warning:
            top = self._draw_warning(canvas, top) - 1 * mm
        with canvas.tag("P"):
            if self.label:
                top = _write(canvas, self.label, MARGIN, top, MUTED, end=" ")
            _write(canvas, self.value, MARGIN, top, NEAR_BLACK)

    def _draw_warning(self, canvas, top):
        width, height = self.warning.width + 2 * self.PILL, self.warning.height
        with canvas.decoration():
            canvas.setFillColor(HexColor(WARNING))
            canvas.roundRect(MARGIN, top - height, width, height, 1 * mm, 0, 1)
        with canvas.tag("P"):
            return _write(canvas, self.warning, MARGIN + self.PILL, top, WHITE)


class _Band:
    """The club, and below it the number and the year, on the colour of the club."""

    def __init__(self, content, size):
        sizes = {"size": size, "minimum": CLUB_SIZES[-1]}
        self.club = fit(content.club, BOLD, INNER, HEIGHT, lines=2, **sizes)
        self.columns = []
        room = INNER
        if content.member_since:
            since = _column(_("Member since"), content.member_since, INNER * 0.4)
            room -= max(part.width for part in since) + GAP
            self.columns.append((WIDTH - MARGIN - (INNER - room - GAP), since))
        number = _column(_("Membership card no."), content.number, room, lines=2)
        self.columns.insert(0, (MARGIN, number))
        self.rows = max(
            sum(part.height for part in parts) for _x, parts in self.columns
        )
        self.height = 2 * BAND_PADDING + self.club.height + 1.2 * mm + self.rows

    def draw(self, canvas, colour):
        top = self.height - BAND_PADDING
        with canvas.tag("P"):
            top = _write(canvas, self.club, MARGIN, top, colour) - 1.2 * mm
        for x, (label, value) in self.columns:
            with canvas.tag("P"):
                below = _write(canvas, label, x, top, colour, end=" ")
                _write(canvas, value, x, below, colour)


def _column(label, value, width, lines=1):
    """A small label and its value, one above the other."""
    return (
        _one_line(label, REGULAR, width, LABEL),
        fit(value, BOLD, width, HEIGHT, lines=lines, **VALUE),
    )


# ---------------------------------------------------------------------------
# Back
# ---------------------------------------------------------------------------


def _back(canvas, content, palette):
    with canvas.decoration():
        _paint(canvas, palette.band, 0, HEIGHT - BACK_BAND, WIDTH, BACK_BAND)
        _paint(canvas, palette.stripe, 0, HEIGHT - BACK_BAND - STRIPE, WIDTH, STRIPE)
    top = HEIGHT - BACK_BAND - STRIPE - 4 * mm
    _qr_code(canvas, content.qr, top - QR_SIZE)

    x = MARGIN + QR_SIZE + GAP
    width = WIDTH - MARGIN - x
    label = fit(
        _("Scan with a phone to read name, club and card number."),
        REGULAR,
        width,
        12 * mm,
        **LABEL,
    )
    with canvas.tag("P"):
        below = _write(canvas, label, x, top, MUTED)
    floor = _barcode(canvas, content.barcode)
    _contacts(canvas, content, x, below - 2.5 * mm, width, floor)


def _qr_code(canvas, rows, bottom):
    module = QR_SIZE / len(rows)
    dots = []
    for number, row in enumerate(rows):
        start = None
        for column, dark in enumerate([*row, False]):
            if dark and start is None:
                start = column
            elif not dark and start is not None:
                y = bottom + (len(rows) - number - 1) * module
                x = MARGIN + start * module
                dots.append((x, y, (column - start) * module, module))
                start = None
    alternative = _(
        "QR code with the name, the club, the card number and the expiry date"
    )
    box = (MARGIN, bottom, MARGIN + QR_SIZE, bottom + QR_SIZE)
    _figure(canvas, dots, alternative, box)


def _barcode(canvas, pattern):
    """Draw the bars and their label at the bottom. Return where the free space ends."""
    bar = min(INNER / len(pattern), BAR_LARGEST) if pattern else 0
    if bar < BAR_MINIMUM:
        return MARGIN
    label = _one_line(_("Card number for barcode readers"), REGULAR, INNER, LABEL)
    bottom = 4.4 * mm + label.height
    bars = []
    for index, dark in enumerate(pattern):
        if dark == "1" and pattern[index - 1 : index] != "1":
            end = pattern.find("0", index)
            count = (len(pattern) if end < 0 else end) - index
            bars.append((MARGIN + index * bar, bottom, count * bar, BARCODE_HEIGHT))
    box = (MARGIN, bottom, MARGIN + len(pattern) * bar, bottom + BARCODE_HEIGHT)
    _figure(canvas, bars, _("Barcode with the card number"), box)
    with canvas.tag("P"):
        _write(canvas, label, MARGIN, bottom - 0.4 * mm, MUTED)
    return bottom + BARCODE_HEIGHT + 2 * mm


def _figure(canvas, areas, alternative, box):
    """Black areas in one path: drawn one by one, thin white lines can show."""
    path = canvas.beginPath()
    for area in areas:
        path.rect(*area)
    with canvas.tag("Figure", alternative, box):
        canvas.setFillColor(HexColor("#000000"))
        canvas.drawPath(path, stroke=0, fill=1)


def _contacts(canvas, content, x, top, width, bottom):
    if not (content.address or content.contacts):
        return
    heading = _one_line(_("Club contacts"), BOLD, width, CONTACT)
    room = top - heading.height - bottom
    # The lines of the address as the club wrote them, or one after the other when that
    # leaves the text larger.
    address = content.address
    texts = fit([*address, *content.contacts], REGULAR, width, room, **CONTACT)
    if len(address) > 1 and (texts.is_cut or texts.size < COMFORTABLE):
        joined = [", ".join(address)]
        other = fit([*joined, *content.contacts], REGULAR, width, room, **CONTACT)
        if (not other.is_cut, other.size) >= (not texts.is_cut, texts.size):
            address, texts = joined, other
    with canvas.tag("H2"):
        top = _write(canvas, heading, x, top, NEAR_BLACK)
    parts = [texts.part(0, len(address))] if address else []
    parts += [texts.part(i, i + 1) for i in range(len(address), len(texts.paragraphs))]
    for part in parts:
        with canvas.tag("P"):
            top = _write(canvas, part, x, top, NEAR_BLACK)


# ---------------------------------------------------------------------------
# Tools
# ---------------------------------------------------------------------------


def _one_line(text, font, width, sizes):
    return fit(text, font, width, HEIGHT, lines=1, **sizes)


def _write(canvas, text, x, top, colour, end=""):
    """
    Write the lines from ``top`` down, and return where the next text can start.

    ``end`` is the space after a label: without it, who listens hears one word.
    """
    canvas.setFillColor(HexColor(colour))
    canvas.setFont(text.font, text.size)
    *first, last = text.lines
    for line in (*first, last + end):
        canvas.drawString(x, top - BASELINE * text.size, line)
        top -= text.leading
    return top


def _paint(canvas, colour, x, y, width, height):
    canvas.setFillColor(HexColor(colour))
    canvas.rect(x, y, width, height, stroke=0, fill=1)
