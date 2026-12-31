"""The error of a box goes under the box and its label, on a line of its own."""

import pytest
from bs4 import BeautifulSoup

from .css_page import CSS, rules

THEMES = sorted(folder.name for folder in (CSS / "themes").iterdir() if folder.is_dir())
BOX = """
<div class="form-group form-group--error form-check">
  <input type="checkbox" class="form-check-input">
  <label>I am at least 18 years old</label>
  <button type="button" class="field-help-btn">?</button>
  <p class="form-help-text">Help</p>
  <ul class="form-errors"><li>Tick this box.</li></ul>
</div>
"""


def style(element, theme):
    """What the stylesheets say about an element, the strongest rule last."""
    found = {}
    for _order, selector, declarations in rules("base.css", f"themes/{theme}/main.css"):
        if selector.match(element):
            found |= declarations
    return found


@pytest.mark.parametrize("theme", THEMES)
def test_the_error_has_its_own_line_and_the_label_stays_by_the_box(theme):
    row = BeautifulSoup(BOX, "html.parser").div

    assert style(row, theme)["flex-wrap"] == "wrap"
    assert style(row.find("ul"), theme)["flex"] == "1 0 100%"
    assert style(row.find("p"), theme)["flex"] == "1 0 100%"
    # A long label takes the space that is left. With its own width it would go to a new
    # line, away from the box.
    assert style(row.find("label"), theme)["flex"] == "1 1 0"
