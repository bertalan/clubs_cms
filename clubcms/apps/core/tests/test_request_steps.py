"""The mark of the step where a membership request is now."""

from apps.core.tests.css_page import Page
from apps.core.tests.test_theme_contrast import UI_MINIMUM, every_mode, every_theme

STEPS = """<html><body><section class="page-request-detail"><nav class="request-stepper">
  <ol class="request-stepper__list">
    <li class="request-stepper__step request-stepper__step--current" aria-current="step">
      <span class="request-stepper__indicator"><span class="request-stepper__dot"></span></span>
      <span class="request-stepper__label">Under Review</span>
    </li>
  </ol>
</nav></section></body></html>"""


@every_theme
@every_mode
def test_the_mark_of_the_current_step_can_be_seen(slug, mode):
    page = Page(slug, mode, STEPS)

    assert page.border_contrast(page.soup.select_one(".request-stepper__dot")) >= UI_MINIMUM
