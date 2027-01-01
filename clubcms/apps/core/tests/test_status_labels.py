"""Every state of a registration has a label with a colour."""

from pathlib import Path

import pytest
from django.conf import settings

from apps.core.tests import css_page
from apps.events.models import EventRegistration

CSS = Path(settings.BASE_DIR) / "static" / "css"
STATES = {
    key
    for name in ("status", "payment_status")
    for key, _ in EventRegistration._meta.get_field(name).choices
}


THEMES = ["velocity", "heritage", "terra", "zen", "clubs", "tricolore"]


@pytest.mark.parametrize("theme", THEMES)
@pytest.mark.parametrize("state", sorted(STATES))
def test_the_state_has_a_colour(theme, state):
    styles = (CSS / "base.css").read_text() + (CSS / "themes" / theme / "main.css").read_text()

    assert f".badge--{state}" in styles


@pytest.mark.parametrize("theme", THEMES)
def test_two_buttons_of_a_registration_are_as_tall_as_each_other(theme):
    """On a phone a long text goes on two lines, and the button beside it stayed low."""
    html = """<html><body><table class="page-registrations__table"><tr>
    <td class="page-registrations__cell page-registrations__cell--actions">
    <a class="btn btn--secondary btn--sm">See the payment</a>
    <form class="page-registrations__cancel-form"><button class="btn btn--sm">Cancel</button></form>
    </td></tr></table></body></html>"""
    page = css_page.Page(theme, "light", html, width=360)

    # A flex box stretches what it has inside, and the button is inside the form.
    for box in (page.soup.td, page.soup.form):
        assert page.property(box, "display") == "flex"
        assert page.property(box, "align-items") in (None, "stretch")
