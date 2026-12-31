"""Each type of alert says what it is with its name and an icon, not with the colour alone."""

import pytest
from bs4 import BeautifulSoup
from wagtail.rich_text import RichText

from apps.website.blocks import AlertBlock

NAMES = {"info": "Info", "success": "Success", "warning": "Warning", "danger": "Danger"}


def alert(kind):
    value = {"message": RichText("<p>Road closed.</p>"), "alert_type": kind, "dismissible": True}
    html = AlertBlock().render(value)
    return BeautifulSoup(html, "html.parser").find(class_="block-alert")


def test_the_names_are_those_of_the_block():
    choices = AlertBlock().child_blocks["alert_type"].field.choices

    assert {value: str(label) for value, label in choices if value} == NAMES


@pytest.mark.parametrize("kind", NAMES)
def test_the_type_can_be_heard_before_the_message(kind):
    box = alert(kind)

    assert box["data-type"] == kind
    assert box.get_text(" ", strip=True).startswith(f"{NAMES[kind]} Road closed.")
    assert "sr-only" in box.find(string=NAMES[kind]).parent["class"]


def test_every_type_has_its_own_icon():
    icons = [alert(kind).find("i") for kind in NAMES]

    assert all(icon["aria-hidden"] == "true" for icon in icons)
    assert len({tuple(icon["class"]) for icon in icons}) == len(NAMES)
