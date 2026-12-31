"""
Text that fits its place: measured, wrapped, made smaller, and cut only at the end.
"""

import re
import unicodedata
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

# Not in requirements.txt: it comes with Wagtail, which cannot work without it.
from anyascii import anyascii
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont

FONTS = Path(__file__).parent / "fonts"
REGULAR = "SourceSans3-Regular"
BOLD = "SourceSans3-Bold"

# The height of a line, and where its letters stand on it, for a font of size 1.
LEADING = 1.2
BASELINE = 0.9

ELLIPSIS = "…"
STEP = 0.25


@lru_cache(maxsize=1)
def register_fonts():
    """Give the fonts to ReportLab, which puts in the PDF only the letters used."""
    for name in (REGULAR, BOLD):
        pdfmetrics.registerFont(TTFont(name, FONTS / f"{name}.ttf"))


def printable(text) -> str:
    """
    The text on one line, with letters that the font has.

    The font has the Latin, Greek and Cyrillic alphabets. A name in another one is
    written in Latin letters, because an empty box says nothing. Emoji go away.
    """
    register_fonts()
    known = pdfmetrics.getFont(REGULAR).face.charToGlyph
    letters = []
    for letter in unicodedata.normalize("NFC", str(text)):
        if ord(letter) in known or letter.isspace():
            letters.append(letter)
        elif unicodedata.category(letter)[0] in "LMN":
            letters.append(anyascii(letter))
    return " ".join("".join(letters).split())


def measure(text, font, size) -> float:
    register_fonts()
    return pdfmetrics.stringWidth(text, font, size)


@dataclass(frozen=True)
class Fitted:
    """
    Paragraphs of lines that fit their place, in the size that was possible.

    A line that ends between two words keeps the space: who listens to the text, or
    copies it, gets two words.
    """

    paragraphs: tuple[tuple[str, ...], ...]
    font: str
    size: float
    is_cut: bool = False

    @property
    def lines(self) -> list[str]:
        return [line for lines in self.paragraphs for line in lines]

    @property
    def leading(self) -> float:
        return self.size * LEADING

    @property
    def height(self) -> float:
        return len(self.lines) * self.leading

    @property
    def width(self) -> float:
        return max(measure(line.rstrip(), self.font, self.size) for line in self.lines)

    def part(self, start, stop=None) -> "Fitted":
        return Fitted(self.paragraphs[start:stop], self.font, self.size, self.is_cut)


def fit(paragraphs, font, width, height, *, size, minimum, lines=None) -> Fitted:
    """
    The largest text up to ``size`` that fits the place, in at most ``lines`` lines.

    ``paragraphs`` is a text or a list of texts that start on a new line. The text is
    wrapped, then made smaller. Below ``minimum`` nobody can read, so there long words
    are broken. What is still left over ends with an ellipsis.
    """
    if isinstance(paragraphs, str):
        paragraphs = [paragraphs]

    def room(at):
        fitting = int(height / (at * LEADING) + 0.001)
        return max(1, min(fitting, lines or fitting))

    for break_words in (False, True):
        for at in _sizes(size, minimum):
            wrapped = [_wrap(text, font, at, width, break_words) for text in paragraphs]
            if None not in wrapped and sum(map(len, wrapped)) <= room(at):
                return _fitted(wrapped, font, at)
    return _fitted(_cut(wrapped, room(at), font, at, width), font, at, is_cut=True)


def _sizes(size, minimum):
    while size > minimum:
        yield size
        size -= STEP
    yield minimum


def _cut(wrapped, room, font, size, width):
    """The longest paragraph loses its lines first, and shows that it did."""
    while sum(map(len, wrapped)) > room and max(map(len, wrapped)) > 1:
        longest = max(wrapped, key=len)
        longest.pop()
        longest[-1] = _shorten(longest[-1].rstrip() + ELLIPSIS, font, size, width)
    return wrapped[:room]


def _fitted(wrapped, font, size, is_cut=False):
    for lines in wrapped[:-1]:
        lines[-1] += " "
    return Fitted(tuple(map(tuple, wrapped)), font, size, is_cut)


def _wrap(text, font, size, width, break_words=False):
    """The lines of a paragraph, or None if a word is too long and may not break."""
    lines = [""]
    for word in text.split():
        longer = f"{lines[-1]} {word}".strip()
        if measure(longer, font, size) <= width:
            lines[-1] = longer
            continue
        if lines[-1]:
            lines[-1] += " "
        if measure(word, font, size) > width:
            if not break_words:
                return None
            *full, word = _break(word, font, size, width)
            lines += full
        lines.append(word)
    return [line for line in lines if line]


def _break(word, font, size, width):
    """A long word in pieces, after a sign like the @ of an address if there is one."""
    pieces = []
    while measure(word, font, size) > width:
        end = 1
        while measure(word[: end + 1], font, size) <= width:
            end += 1
        signs = [sign.end() for sign in re.finditer(r"[-@./_]", word[:end])]
        end = signs[-1] if signs else end
        pieces.append(word[:end])
        word = word[end:]
    return [*pieces, word]


def _shorten(line, font, size, width):
    while measure(line, font, size) > width and len(line) > len(ELLIPSIS):
        line = line.removesuffix(ELLIPSIS)[:-1].rstrip() + ELLIPSIS
    return line
