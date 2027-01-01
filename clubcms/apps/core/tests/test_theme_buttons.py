"""Where a button ends is easy to see (WCAG 1.4.11), in every theme and in every state."""

import pytest

from apps.core.theming.colour import UI_MINIMUM
from apps.core.theming.contract import SAMPLE_SCHEMES

from .css_page import Page, ratio
from .test_theme_contrast import (
    LEGACY,
    LINKS_AS_MAIN_BUTTONS,
    MAIN_BUTTONS,
    WITHOUT_AN_EDGE,
    club,
    edge,
    every_mode,
    every_state,
    every_theme,
    hard_to_tell,
    unreadable,
)

DARK_SCHEMES = {name: own for name, (mode, own) in SAMPLE_SCHEMES.items() if mode == "dark"}
# The colours of the theme, and those of a club.
every_dark_page = pytest.mark.parametrize("own", [None, *DARK_SCHEMES.values()], ids=["theme", *DARK_SCHEMES])
LIGHT_SCHEMES = {name: own for name, (mode, own) in SAMPLE_SCHEMES.items() if mode == "light"}

# The buttons with a full background, in the boxes that they have on the pages.
FILLED = """
<html><body><main>
  <div class="page-contact"><form class="page-contact__form"><div class="page-contact__submit">
    <button class="btn btn-primary">Send Message</button>
  </div></form></div>
  <div class="auth-card"><button class="btn btn--primary btn-block">Log in</button></div>
  <div class="pricing-card"><a href="#" class="btn btn-primary">Choose</a></div>
  <section class="page-notification-prefs"><form class="page-notification-prefs__form">
    <fieldset class="page-notification-prefs__fieldset"><div class="page-notification-prefs__field">
      <button class="btn btn-primary">Turn on</button>
    </div></fieldset>
    <div class="page-notification-prefs__actions">
      <button class="page-notification-prefs__submit">Save Preferences</button>
    </div>
  </form></section>
</main></body></html>
"""
SEARCH = """
<html><body><main><section class="page-search">
  <form class="search-form">
    <div class="search-form__row"><div class="search-form__input-wrap">
      <input type="search" class="search-form__input">
      <button class="search-form__btn">Search</button>
    </div></div>
    <nav class="search-form__tabs">
      <a href="#" class="search-form__tab search-form__tab--active">All</a>
      <a href="#" class="search-form__tab">Events</a>
    </nav>
    <div class="search-geo">
      <button class="search-geo__btn">Near me</button>
      <button class="search-geo__btn search-geo__btn--active">Near me</button>
      <label class="search-geo__chip">25 km</label>
      <label class="search-geo__chip"><input type="radio" class="sr-only" checked>50 km</label>
      <button class="search-geo__clear">Clear</button>
    </div>
  </form>
</section></main></body></html>
"""
# The second choice and what cannot be undone, where the pages have them.
OTHERS = """
<html><body><main>
  <form class="page-account-profile"><div class="page-account-profile__actions">
    <button class="btn btn--primary">Save Profile</button>
    <a href="#" class="btn btn--secondary">Privacy Settings</a>
  </div></form>
  <div class="request-detail-card"><div class="request-detail-actions">
    <button class="btn btn--danger">Cancel Request</button>
    <a href="#" class="btn btn--secondary">Back</a>
  </div></div>
  <div class="page-registrations"><table class="page-registrations__table"><tr class="page-registrations__row">
    <td class="page-registrations__cell page-registrations__cell--actions">
      <button class="btn btn--danger btn--sm">Cancel</button></td>
  </tr></table></div>
</main></body></html>
"""


@pytest.mark.parametrize("slug", [slug for slug in LEGACY if slug not in WITHOUT_AN_EDGE])
@every_state
def test_a_full_button_is_not_lost_on_a_light_page(slug, state):
    assert hard_to_tell(Page(slug, "light", FILLED, state), "a, button") == ""


@every_theme
@every_dark_page
@every_state
def test_a_full_button_is_not_lost_on_a_dark_page(slug, own, state):
    page = Page(slug, "dark", FILLED, state, club=own and club(slug, "dark", own))

    assert hard_to_tell(page, "a, button") == ""
    assert unreadable(page) == ""


@pytest.mark.parametrize("slug", [slug for slug in LEGACY if slug not in WITHOUT_AN_EDGE])
@pytest.mark.parametrize("own", LIGHT_SCHEMES.values(), ids=LIGHT_SCHEMES)
@every_state
def test_a_full_button_is_not_lost_with_the_colours_of_a_club(slug, own, state):
    variables = club(slug, "light", own)
    main = Page(slug, "light", MAIN_BUTTONS, state, club=variables)
    filled = Page(slug, "light", FILLED, state, club=variables)

    links = ", .event-card__cta" if slug in LINKS_AS_MAIN_BUTTONS else ""
    assert hard_to_tell(main, f"main .btn{links}") == ""
    assert hard_to_tell(filled, "a, button") == ""
    assert unreadable(main) == ""


@every_theme
@every_mode
@every_state
def test_the_second_choice_and_the_danger_look_like_buttons(slug, mode, state):
    for own in [None, *(one for of, one in SAMPLE_SCHEMES.values() if of == mode)]:
        page = Page(slug, mode, OTHERS, state, club=own and club(slug, mode, own))

        assert hard_to_tell(page, ".btn--secondary, .btn--danger") == ""
        assert unreadable(page) == ""


@every_theme
@every_mode
def test_the_danger_is_red_and_the_second_choice_is_only_a_line(slug, mode):
    page = Page(slug, mode, OTHERS)

    for button in page.soup.select(".btn--danger"):
        [(red, green, blue, _)] = page.fills(button)
        assert red > 3 * max(green, blue)
    for button in page.soup.select(".btn--secondary"):
        assert page.backgrounds(button) == page.backgrounds(button.parent)


@every_theme
@every_mode
@every_state
def test_the_buttons_of_the_search_are_not_lost(slug, mode, state):
    for own in [None, *(one for of, one in SAMPLE_SCHEMES.values() if of == mode)]:
        page = Page(slug, mode, SEARCH, state, club=own and club(slug, mode, own))
        field, button = page.soup.select(".search-form__input, .search-form__btn")

        # The field and its button share one border.
        assert edge(page, button, page.backgrounds(field)) >= UI_MINIMUM
        assert hard_to_tell(page, "[class^=search-geo__]") == ""
        assert unreadable(page) == ""


@every_theme
@every_mode
def test_the_choice_of_the_search_is_not_as_the_others(slug, mode):
    """The one that is chosen has another background, which is easy to tell from theirs."""
    for own in [None, *(one for of, one in SAMPLE_SCHEMES.values() if of == mode)]:
        page = Page(slug, mode, SEARCH, club=own and club(slug, mode, own))
        for name, mark in (
            ("search-form__tab", ".search-form__tab--active"),
            ("search-geo__btn", ".search-geo__btn--active"),
            ("search-geo__chip", ":has(input)"),
        ):
            [chosen] = page.soup.select(f".{name}{mark}")
            [other] = page.soup.select(f".{name}:not({mark})")
            [one], [two] = page.backgrounds(chosen), page.backgrounds(other)

            assert ratio(one, two) >= UI_MINIMUM, name
