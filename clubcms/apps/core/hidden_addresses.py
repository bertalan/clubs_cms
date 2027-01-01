"""
Hides the email addresses in the HTML of a page, at the moment it is shown.

Staff write addresses inside texts of every kind, and what they saved does not change. An
address in the text becomes the link of the tag ``hidden_email``. Where a link cannot be, such
as inside another link, a button or a description for search engines, it is spelled.
"""

import re
from html import unescape
from urllib.parse import unquote

# After "@" or "/" it is the name of a profile or a part of a link. A name of a file such as
# logo@2x.png is only in attributes, and the ones with files are not read.
ADDRESS = re.compile(
    r"(?<![\w.%+/@-])[\w.%+-]+@[\w-]+(?:\.[\w-]+)*\.[^\W\d_]{2,}"
)
# Comments, and elements whose text is not text of the page, are one piece. So is a tag.
MARKUP = re.compile(
    r"""<!--.*?-->|<(?P<raw>script|style|textarea)\b.*?</(?P=raw)\s*>"""
    r"""|<(?P<end>/?)(?P<name>[a-z][\w-]*)(?:[^<>"']|"[^"]*"|'[^']*')*>""",
    re.DOTALL | re.IGNORECASE,
)
MAILTO = re.compile(r"""\shref=(["'])\s*mailto:([^"'?]+)(\?[^"']*)?\1""", re.IGNORECASE)
CLASSES = re.compile(r"""\sclass=(["'])(.*?)\1""", re.DOTALL)
STYLE = re.compile(r"""\sstyle=(["'])(.*?)\1""", re.DOTALL)
END_OF_LINK = re.compile(r"</a\s*>", re.IGNORECASE)
# Read by people or by search engines. The value of a field is of who writes there.
TEXTS = re.compile(
    r"""\s(?:alt|title|content|aria-label|placeholder|data-lightbox-caption)=("[^"]*"|'[^']*')""",
    re.IGNORECASE,
)
DATA = re.compile(r"""<script\b[^>]*\stype=["']application/(?:ld\+)?json["']""", re.IGNORECASE)
NO_LINKS_INSIDE = {"a", "button", "label", "option", "summary", "title"}


def spell(text):
    """ "ada [at] club [dot] example", for a text where nothing can be a link."""
    return ADDRESS.sub(lambda found: spelled(found[0]), text)


def spelled(address):
    return address.replace("@", " [at] ").replace(".", " [dot] ")


def hide(html, link):
    """
    *html* without addresses in clear.

    ``link(address, words="", classes="", style="")`` makes the HTML of a link. The address can
    have a subject after it, as in "ada@club.example?subject=Hello". Without *words* the link has
    the ones of the site. The *style* is for the links of a letter, which bring their own look.
    """
    if not ADDRESS.search(html) and "mailto:" not in html:
        return html

    parts, place, open_elements = [], 0, 0

    def add_text(text):
        parts.append(
            spell(text) if open_elements else ADDRESS.sub(lambda found: link(found[0]), text)
        )

    while tag := MARKUP.search(html, place):
        add_text(html[place : tag.start()])
        place, source = tag.end(), tag[0]
        name = (tag["name"] or "").lower()

        if name == "a" and not tag["end"] and (mail := MAILTO.search(source)):
            end = END_OF_LINK.search(html, place)
            words = html[place : end.start() if end else place].strip()
            place = end.end() if end else place
            address = unquote(unescape(mail[2])).strip() + unescape(mail[3] or "")
            classes, style = CLASSES.search(source), STYLE.search(source)
            parts.append(
                link(
                    address,
                    words="" if ADDRESS.search(words) else words,
                    classes=classes[2] if classes else "",
                    style=unescape(style[2]) if style else "",
                )
            )
            continue

        if name in NO_LINKS_INSIDE:
            open_elements = max(0, open_elements + (-1 if tag["end"] else 1))
        if tag["raw"]:
            parts.append(spell(source) if DATA.match(source) else source)
        else:
            parts.append(TEXTS.sub(lambda found: spell(found[0]), source))

    add_text(html[place:])
    return "".join(parts)
