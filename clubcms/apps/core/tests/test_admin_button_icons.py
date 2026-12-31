"""
An icon in a button of the admin needs a size of its own.

Wagtail gives one only to the icons of its own buttons. Without it the drawing takes the whole
button and the text ends outside, where nobody sees it.
"""

import re
from pathlib import Path

import pytest
from django.conf import settings

BASE = Path(settings.BASE_DIR)
TEMPLATES = sorted(
    path
    for folder in ("templates", "apps", "themes")
    for path in (BASE / folder).rglob("*.html")
    if "admin" in str(path.relative_to(BASE))
)
BUTTON = re.compile(r"<(button|a)\b(?P<attributes>(?:[^>{]|\{[{%].*?[}%]\}|\{)*)>(?P<content>.*?)</\1>", re.S)
ICON = re.compile(r"<svg\b[^>]*>|\{% ?icon\b[^%]*%\}")


def icons_without_a_size(html):
    for button in BUTTON.finditer(html):
        if button[1] == "a" and "button" not in button["attributes"]:
            continue
        for icon in ICON.findall(button["content"]):
            if not re.search(r"\bwidth(?:: ?|=)", icon) and "icon-wrapper" not in button["content"]:
                yield icon


def test_the_search_finds_the_mistake():
    icon = '<svg class="icon icon-mail"><use href="#icon-mail"></use></svg>'

    assert list(icons_without_a_size(f'<button class="button">{icon} Send</button>'))
    assert list(icons_without_a_size(f'<a class="button" href="{{% url "x" %}}">{icon} Send</a>'))
    assert list(icons_without_a_size('<button>{% icon name="mail" %} Send</button>'))
    assert not list(icons_without_a_size(icon))


@pytest.mark.parametrize("path", TEMPLATES, ids=lambda path: path.name)
def test_an_icon_leaves_room_for_the_text_of_its_button(path):
    assert list(icons_without_a_size(path.read_text())) == []
