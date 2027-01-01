"""Every state of a registration has a label with a colour."""

from pathlib import Path

import pytest
from django.conf import settings

from apps.events.models import EventRegistration

CSS = Path(settings.BASE_DIR) / "static" / "css"
STATES = {
    key
    for name in ("status", "payment_status")
    for key, _ in EventRegistration._meta.get_field(name).choices
}


@pytest.mark.parametrize("theme", ["velocity", "heritage", "terra", "zen", "clubs", "tricolore"])
@pytest.mark.parametrize("state", sorted(STATES))
def test_the_state_has_a_colour(theme, state):
    styles = (CSS / "base.css").read_text() + (CSS / "themes" / theme / "main.css").read_text()

    assert f".badge--{state}" in styles
