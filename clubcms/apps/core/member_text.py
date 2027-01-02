"""
The formatted text of the contribution forms.

The public pages and the panel show this HTML as it is stored. So nothing of what a browser
sends goes into it as it is: the text is read piece by piece and written again with the few
elements of ``TAGS``, in the shape that the editor of the panel can hold. The reading never
builds a tree: no order of the tags can make the result much longer than the text.
"""

import re
from html import escape
from html.parser import HTMLParser
from itertools import groupby

import nh3

HTML = "html"  # In the field ``body_format``. Any other value is plain text.
# About a hundred pages. The time of nh3 grows with the square of the signs to escape in a
# paragraph: for this many it is half a second, for the 2.5 MB that Django accepts over a minute.
MAX_LENGTH = 200_000

TAGS = {"p", "br", "h3", "b", "i", "ul", "ol", "li", "a"}
RULES = {
    "tags": TAGS,
    "attributes": {"*": set(), "a": {"href"}},  # nh3 would allow "lang" and "title" everywhere.
    "url_schemes": {"http", "https"},
    "link_rel": None,
}

STYLES = {"b": "b", "strong": "b", "i": "i", "em": "i"}
LISTS = {"ul", "ol"}
HEADINGS = {"h1", "h2", "h3", "h4", "h5", "h6"}
# The text after one of these is not on the same line as the text before it.
BLOCKS = HEADINGS | {
    "address", "article", "aside", "blockquote", "body", "caption", "center", "dd", "details",
    "dialog", "div", "dl", "dt", "fieldset", "figcaption", "figure", "footer", "form", "header",
    "hr", "legend", "main", "nav", "p", "pre", "section", "summary", "table", "tbody", "td",
    "tfoot", "th", "thead", "tr",
}
# What is inside these is not a text that somebody wrote.
NOT_TEXT = {
    "iframe", "math", "noscript", "object", "script", "select", "style", "svg", "template",
    "textarea", "title",
}

SPACES = re.compile(r"[ \t\n\r\f\v\xa0]+")
CONTROLS = re.compile(r"[\x00-\x08\x0e-\x1f\x7f-\x9f]")
# A character as a number. Python refuses to read a very long one; a browser shows the sign of an
# unknown character, as for every number over 1,114,111.
NUMBER = re.compile(r"&#0*([0-9]+)")
VISIBLE = re.compile(r"[^\s\u00ad\u200b-\u200f\u2028-\u202e\u2060-\u206f\ufeff]")
# A browser reads a backslash as a slash, and Wagtail looks for links by their angle brackets.
ADDRESS = re.compile(r'https?://[^/?#\s\x00-\x20\x7f"<>\\]+[^\s\x00-\x20\x7f"<>\\]*', re.IGNORECASE)


def clean_member_html(html):
    """The text of a member with only the elements of ``TAGS``, or "" if there is no text."""
    html = NUMBER.sub(lambda number: f"&#{number[1][:8]}", html)
    reader = _Reader()
    # Without close(), which in some versions of Python reads again and again what an unclosed
    # tag leaves behind. The space at the end completes an entity without its semicolon.
    reader.feed(f"{html} ")
    # Nothing is left to remove here: nh3 has the last word if the code above is wrong.
    return nh3.clean(_write(reader.blocks), **RULES).replace("<br>", "<br/>")


class _Reader(HTMLParser):
    """
    Divides a text into ``blocks``: the element, and the pieces of text with their format.

    A list inside a list becomes part of the outer one.
    """

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.blocks = []
        self.pieces = None  # of the block that is open
        self.lists = []
        self.heading = False
        self.styles = {"b": 0, "i": 0}
        self.link = ""
        self.link_has_text = False
        self.ignored = []

    def handle_starttag(self, tag, attrs):
        if self.ignored or tag in NOT_TEXT:
            if not self.ignored or self.ignored[0] == tag:
                self.ignored.append(tag)
        elif tag in STYLES:
            self.styles[STYLES[tag]] += 1
        elif tag == "a":
            self.link, self.link_has_text = _address(dict(attrs).get("href")), False
        elif tag == "br":
            self._end_link()
            self._add("\n")
        elif tag in LISTS:
            self._end_block()
            self.lists.append(tag)
        elif tag == "li":
            self._end_block()
        elif tag in BLOCKS:
            self._end_line()
            self.heading = tag in HEADINGS

    def handle_endtag(self, tag):
        if self.ignored:
            if self.ignored[0] == tag:
                self.ignored.pop()
        elif tag in STYLES:
            self.styles[STYLES[tag]] = max(0, self.styles[STYLES[tag]] - 1)
        elif tag == "a":
            self.link = ""
        elif tag in LISTS:
            self._end_block()
            if self.lists:
                self.lists.pop()
        elif tag == "li":
            self._end_block()
        elif tag in BLOCKS:
            self._end_line()
            self.heading = False

    def handle_data(self, data):
        if not self.ignored:
            self._add(SPACES.sub(_one_space, CONTROLS.sub("", data)))

    def parse_html_declaration(self, i):
        """Some versions of Python stop with an error at "<![x[": a browser skips it."""
        return self.parse_bogus_comment(i)

    def _add(self, text):
        # Spaces at the start and at the end of a line, or after another space, are not shown.
        before = self.pieces[-1][0][-1] if self.pieces else "\n"
        if not self.pieces or (text != "\n" and before in " \n"):
            text = text.lstrip()
        elif text == "\n" and before == " ":
            words, *formats = self.pieces.pop()
            if words != " ":
                self.pieces.append((words[:-1], *formats))
        elif before == "\xa0":
            text = text.removeprefix(" ")
        if not text:
            return
        if self.pieces is None:
            self.pieces = []
            element = self.lists[0] if self.lists else "h3" if self.heading else "p"
            self.blocks.append((element, self.pieces))
        self.link_has_text = self.link_has_text or bool(VISIBLE.search(text))
        link = "" if text == "\n" else self.link
        self.pieces.append((text, self.styles["b"] > 0, self.styles["i"] > 0, link))

    def _end_line(self):
        """A paragraph ends. In a list it is only a new line of the same item."""
        if self.lists:
            self._end_link()
            if self.pieces and self.pieces[-1][0] != "\n":
                self._add("\n")
        else:
            self._end_block()

    def _end_block(self):
        self.pieces = None
        self._end_link()

    def _end_link(self):
        """
        A link ends with its line, also if its tag is still open.

        The panel loses a new line inside a link, and with a link on each line one long address
        could be repeated thousands of times.
        """
        if self.link_has_text:
            self.link, self.link_has_text = "", False


def _one_space(spaces):
    """Non-breaking spaces stay only without others: the panel can lose them next to a space."""
    return " " if spaces[0].strip("\xa0") else spaces[0]


def _address(href):
    """The address if it can be the one of a link, or ""."""
    address = (href or "").strip().replace(" ", "%20")
    if not ADDRESS.fullmatch(address):
        return ""
    # nh3 knows which hosts and ports do not exist. Asked here, the text stays without a link.
    return address if "href" in nh3.clean(f'<a href="{escape(address)}">', **RULES) else ""


def _write(blocks):
    lines = [(element, text) for element, pieces in blocks if (text := _write_line(pieces))]
    html = []
    for element, same_element in groupby(lines, key=lambda line: line[0]):
        if element in LISTS:
            items = "".join(f"<li>{text}</li>" for _, text in same_element)
            html.append(f"<{element}>{items}</{element}>")
        else:
            html.extend(f"<{element}>{text}</{element}>" for _, text in same_element)
    return "".join(html)


def _write_line(pieces):
    """The text of a block, with the formats in the order of Wagtail: link, bold, italic."""
    while pieces and not pieces[-1][0].strip():
        pieces.pop()
    if not any(VISIBLE.search(piece[0]) for piece in pieces):
        return ""
    last = pieces[-1]
    pieces[-1] = (last[0].rstrip(), *last[1:])

    html = []
    for link, linked in groupby(pieces, key=lambda piece: piece[3]):
        linked = list(linked)
        text = "".join(
            _write_styles(bold, italic, "".join(piece[0] for piece in same_style))
            for (bold, italic), same_style in groupby(linked, key=lambda piece: piece[1:3])
        )
        if link and any(VISIBLE.search(piece[0]) for piece in linked):
            text = f'<a href="{escape(link)}">{text}</a>'
        html.append(text)
    return "".join(html)


def _write_styles(bold, italic, text):
    html = escape(text, quote=False).replace("\n", "<br/>")
    if italic:
        html = f"<i>{html}</i>"
    return f"<b>{html}</b>" if bold else html
