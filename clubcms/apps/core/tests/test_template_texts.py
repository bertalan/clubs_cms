"""No template shows or reads aloud a text written in one language only."""

import re
from html.parser import HTMLParser
from pathlib import Path

from django.conf import settings

BASE_DIR = Path(settings.BASE_DIR)
TEMPLATES = [
    *(BASE_DIR / "templates").rglob("*.html"),
    *(BASE_DIR / "apps").glob("*/templates/**/*.html"),
]

TRANSLATED = re.compile(
    r"\{%\s*(blocktrans(?:late)?|comment)\b.*?\{%\s*end\1\s*%\}|\{#.*?#\}"
    r"|\{% block body_class %\}.*?\{% endblock %\}",
    re.DOTALL,
)
TAG = re.compile(r"\{%.*?%\}|\{\{.*?\}\}", re.DOTALL)
# {{ value|default:"Text" }}, but not {{ value|default:_("Text") }}
FALLBACK = re.compile(r"""\|default(?:_if_none)?:["']([A-Z][^"']*)["']""")
READ_ALOUD = {"alt", "aria-label", "aria-description", "aria-roledescription", "placeholder", "title"}
# Names, units and commands are the same in every language.
SAME_EVERYWHERE = re.compile(
    r"Amazon S3|Facebook|GitHub|Instagram|LinkedIn|RSS|Twitter|YouTube|\bkm\b"
    r"|python manage\.py [a-z ]+"
)
WORD = re.compile(r"[^\W\d_]{2,}")


class Texts(HTMLParser):
    def __init__(self, source):
        super().__init__()
        self.in_code = False
        self.found = []
        self.feed(source)
        self.close()

    def handle_starttag(self, tag, attrs):
        self.in_code = tag in ("script", "style")
        for name, value in attrs:
            # The scripts show or read aloud the data-…-label attributes.
            if name in READ_ALOUD or name.endswith("-label"):
                self.found.append(value or "")

    def handle_endtag(self, tag):
        self.in_code = False

    def handle_data(self, data):
        if not self.in_code:
            self.found.append(data)


def fixed_texts(source):
    source = TRANSLATED.sub("", source)
    html = TAG.sub("", source)
    if html.startswith("data-"):  # an included file with only the attributes of a tag
        html = f"<div {html}>"
    texts = Texts(html).found + FALLBACK.findall(source)
    return [" ".join(t.split()) for t in texts if WORD.search(SAME_EVERYWHERE.sub("", t))]


def test_the_search_finds_every_kind_of_fixed_text():
    source = """
        {# Note #}{% comment %}Note{% endcomment %}
        <p class="big" aria-label="Label">Text {{ value }}</p>
        <input placeholder="Hint" name="email"><img alt="{% if a %}{{ a }}{% else %}Photo{% endif %}">
        <button>{{ text|default:"Send" }}</button>
        <p title="{% trans 'Good' %}">{% trans "Good" %} {{ n }} km {{ a|default:_("Good") }}</p>
        <p>{% blocktrans %}Good {{ n }}{% endblocktrans %}</p><script>var good = 1;</script>
    """

    assert fixed_texts(source) == ["Label", "Text", "Hint", "Photo", "Send"]


def test_the_search_reads_a_file_with_only_attributes():
    source = """{% load i18n %}data-box data-close-label="{% trans 'Close' %}" data-next-label="Next" """

    assert fixed_texts(source) == ["Next"]


def test_every_text_of_the_templates_can_be_translated():
    fixed = [
        f"{path.relative_to(BASE_DIR)}: {text}"
        for path in TEMPLATES
        for text in fixed_texts(path.read_text())
    ]

    assert len(TEMPLATES) > 150
    assert not fixed, "\n".join(fixed)
