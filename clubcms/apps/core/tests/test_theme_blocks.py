"""The background that an editor chooses for a call to action shows, in every theme."""

from apps.core.theming.colour import contrast
from apps.core.theming.contract import SAMPLE_SCHEMES

from .css_page import Page, to_hex
from .test_theme_contrast import CALL_STYLES, club, every_mode, every_state, every_theme, unreadable

CALL = """
<html><body><main><section class="block-cta" data-style="{}"><div class="container">
  <h2 class="block-cta__title">Come along</h2>
  <div class="block-cta__text"><p>Every <a href="#">Sunday</a>.</p></div>
  <a href="#" class="btn btn-primary">Join</a>
</div></section></main></body></html>
"""


def own_schemes(mode):
    """No colours of a club, then those of each sample."""
    return [None, *(one for of, one in SAMPLE_SCHEMES.values() if of == mode)]


@every_theme
@every_mode
def test_each_background_of_a_call_to_action_is_different(slug, mode):
    for own in own_schemes(mode):
        seen = {}
        for style in CALL_STYLES:
            page = Page(slug, mode, CALL.format(style), club=own and club(slug, mode, own))
            seen[style] = [to_hex(one) for one in page.backgrounds(page.soup.section)]
            if style == "default":
                assert seen[style] == [to_hex(one) for one in page.backgrounds(page.soup.main)]

        # Without a photo an image is a dark band, as it will be with the photo.
        assert seen.pop("image") == seen["dark"]
        # The main colour of Velocity is a gradient too.
        seen.pop("gradient")
        assert len({*map(tuple, seen.values())}) == len(seen)
        assert contrast(*seen["dark"], "#FFFFFF") >= 9
        assert contrast(*seen["light"], "#000000") >= 15


@every_theme
@every_mode
@every_state
def test_a_call_to_action_is_readable_on_each_background(slug, mode, state):
    for own in own_schemes(mode):
        for style in CALL_STYLES:
            page = Page(slug, mode, CALL.format(style), state, club=own and club(slug, mode, own))

            assert unreadable(page) == "", style
