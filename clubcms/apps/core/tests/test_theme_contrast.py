"""
The colours that the stylesheets of the themes really give to a page.

``check_theme`` measures the values of a manifest. Here is the other half: the
stylesheets use the values of the manifest, and every text and every focus outline of
a sample page is easy to see, in light and in dark mode.
"""

import pytest

from apps.core.theming import registry, resolver
from apps.core.theming.colour import TEXT_MINIMUM, UI_MINIMUM
from apps.core.theming.contract import SAMPLE_SCHEMES

from .css_page import Page, colours, to_hex

LEGACY = [
    theme.slug
    for theme in registry.installed().themes.values()
    if theme.stack == "legacy"
]
MODES = ("light", "dark")
STATES = (None, "hover", "focus")

# The classes come from the templates. ``data-token`` names the token of the colour
# of a text, ``data-fill`` the one of a background.
SAMPLE = """
<html><body data-fill="bg">
<aside class="demo-bar"><p><strong>Demo site.</strong> Text. <a href="#">Note</a></p></aside>
<nav class="site-nav"><div class="container">
  <a class="site-nav__logo" href="#"><span class="site-nav__logo-text">Club</span></a>
  <div class="site-nav__links">
    <a href="#" class="nav-link">News</a>
    <a href="#" class="active">Events</a>
    <div class="site-nav__dropdown">
      <button class="site-nav__dropdown-toggle">About us</button>
      <ul class="site-nav__dropdown-menu"><li><a href="#">Board</a></li></ul>
    </div>
    <div class="site-nav__lang"><button class="site-nav__lang-toggle">EN</button></div>
    <div class="site-nav__user">
      <a href="#" class="site-nav__login">Log in</a>
      <a href="#" class="site-nav__cta">Join</a>
    </div>
  </div>
</div></nav>
<main>
  <section class="block-hero-banner page-home__hero"><div class="block-hero-banner__overlay">
    <div class="block-hero-banner__content page-home__hero-panel">
      <h1 class="block-hero-banner__title">Club</h1>
      <p class="block-hero-banner__subtitle">Since 1987.</p>
      <div class="block-hero-banner__actions"><a href="#" class="btn btn-primary">Join</a></div>
    </div>
  </div></section>
  <section class="page-home__spotlight-cta"><div class="page-home__spotlight-cta-inner">
    <h2 class="page-home__spotlight-cta-title">Join us</h2>
    <div class="page-home__spotlight-cta-text rich-text"><p>Ride with us.</p></div>
    <a href="#" class="btn btn-primary page-home__spotlight-cta-button">Join</a>
  </div></section>
  <section class="page-registrations"><h1 class="page-registrations__title">My events</h1></section>
  <section class="page-directory"><h1 class="page-directory__title">Members</h1></section>
  <section class="page-privacy"><h1 class="page-privacy__title">Privacy</h1></section>
  <section class="page-transparency"><h1 class="page-transparency__title">Accounts</h1></section>
  <div class="page-federation__stat">
    <span class="page-federation__stat-number">12</span>
    <span class="page-federation__stat-label">Clubs</span>
  </div>
  <div class="block-alert" data-type="info"><p>Bring <a href="#">your card</a>.</p></div>
  <div class="block-alert" data-type="success"><p>Bring <a href="#">your card</a>.</p></div>
  <div class="block-alert" data-type="warning"><p>Bring <a href="#">your card</a>.</p></div>
  <div class="block-alert" data-type="error"><p>Bring <a href="#">your card</a>.</p></div>
  <section class="block-section" data-bg="primary">
    <h2 class="block-section__title">Garage</h2><p>Every <a href="#">Tuesday</a>.</p>
  </section>

  <h2 data-token="heading">Next rides</h2>
  <p data-token="text">Meet us on Sunday, <a href="#" data-token="link">read more</a>.</p>
  <a href="#" class="btn btn-primary" data-token="on-action" data-fill="action">Join</a>
  <button class="btn btn--primary">Send</button>
  <a href="#" class="btn btn-secondary">All events</a>
  <a href="#" class="btn btn--secondary">All events</a>
  <a href="#" class="btn btn-outline">Details</a>
  <a href="#" class="btn btn--outline">Details</a>

  <section class="page-home__section page-home__section--events">
    <p class="page-home__section-kicker">Agenda</p>
    <a href="#" class="home-events__viewall">All events</a>
    <article class="home-events__card">
      <time class="home-events__card-date">14 Mar 2027</time>
      <h3 class="home-events__card-title"><a href="#">Lake tour</a></h3>
    </article>
  </section>

  <div class="block-card" data-fill="surface">
    <h3 class="block-card__title">Lake tour</h3>
    <p class="block-card__text">Two days around the lake.</p>
    <a href="#" class="block-card__link">Read more</a>
  </div>

  <article class="event-card">
    <span class="event-card__badge" data-variant="open">Open</span>
    <span class="event-card__category-pill">Touring</span>
    <h2 class="event-card__title"><a href="#">Lake tour</a></h2>
    <p class="event-card__excerpt">Two days around the lake.</p>
    <a href="#" class="event-card__cta">Register</a>
    <a href="#" class="event-card__cta event-card__cta--secondary">Details</a>
  </article>

  <a href="#" class="page-events__filter-link" data-active>Touring</a>
  <a href="#" class="page-events__filter-link">Rally</a>

  <div class="block-table__wrapper">
    <table class="block-table__table block-table__table--striped">
      <thead><tr><th>Plan</th></tr></thead>
      <tbody><tr><td>Standard</td></tr><tr><td>Premium</td></tr></tbody>
    </table>
  </div>
  <table class="page-registrations__table data-table">
    <thead><tr><th>Event</th></tr></thead>
    <tbody><tr class="page-registrations__row"><td class="page-registrations__cell">
      <a href="#" class="page-registrations__event-link">Lake tour</a>
    </td></tr></tbody>
  </table>

  <form class="register-form">
    <fieldset class="register-fieldset">
      <legend class="register-fieldset__legend">Passenger</legend>
      <label for="name">Name</label><input id="name" type="text" class="form-input">
      <button class="btn btn--primary btn--block">Register</button>
    </fieldset>
  </form>
  <form class="page-account-profile__form">
    <fieldset class="page-account-profile__fieldset">
      <legend class="page-account-profile__legend">Contacts</legend>
    </fieldset>
    <button class="btn btn--primary page-account-profile__submit">Save</button>
  </form>
  <form class="page-notification-prefs__form">
    <div class="page-notification-prefs__field">
      <label for="news">News</label><p class="form-help-text">Once a week.</p>
    </div>
  </form>
  <article class="membership-card">
    <div class="membership-card__header"><span class="membership-card__type">Standard</span></div>
    <span class="membership-card__category">Member</span>
    <p class="membership-card__number">2027-001</p>
  </article>

  <div>
    <article class="partner-card">
      <h2 class="partner-card__title"><a href="#">Garage one</a></h2>
      <p class="partner-card__excerpt">Tyres and oil.</p>
    </article>
    <article class="partner-card">
      <h2 class="partner-card__title"><a href="#">Garage two</a></h2>
      <p class="partner-card__excerpt">Tyres and oil.</p>
    </article>
    <article class="partner-card">
      <h2 class="partner-card__title"><a href="#">Garage three</a></h2>
      <p class="partner-card__excerpt">Tyres and oil.</p>
    </article>
    <article class="partner-card">
      <h2 class="partner-card__title"><a href="#">Garage four</a></h2>
      <p class="partner-card__excerpt">Tyres and oil.</p>
    </article>
    <article class="partner-card" data-featured>
      <h2 class="partner-card__title"><a href="#">Garage five</a></h2>
      <p class="partner-card__excerpt">Tyres and oil.</p>
    </article>
  </div>
  <article class="member-card">
    <h3 class="member-card__name"><a href="#">Marta</a></h3>
    <p class="member-card__location">Bergamo</p>
  </article>
  <div class="request-banner request-banner--pending">
    <p class="request-banner__text">Your request is waiting.</p>
    <a href="#" class="request-banner__link">Details</a>
  </div>
  <nav class="page-my-events__nav">
    <a href="#" class="page-my-events__nav-link">My events</a>
    <a href="#" class="page-my-events__nav-link page-my-events__nav-link--active">Archive</a>
  </nav>
  <article class="page-my-events__card">
    <h3><a href="#" class="page-my-events__card-link">Lake tour</a></h3>
    <p class="page-my-events__card-meta">14 Mar 2027</p>
    <a href="#" class="page-my-events__btn page-my-events__btn--outline">Remove</a>
    <a href="#" class="page-my-events__btn page-my-events__btn--primary">Register</a>
  </article>
  <div class="helper-detail__guidance"><h3>On the road</h3><p>Stay behind the rail.</p></div>
</main>
<footer class="site-footer" data-fill="footer-bg"><div class="container">
  <div class="site-footer__col">
    <h3 class="site-footer__heading">Club</h3>
    <p class="site-footer__about">Since 1987.</p>
    <div class="site-footer__feeds"><a href="#"><span>News</span></a></div>
  </div>
  <nav class="site-footer__col">
    <ul class="site-footer__list"><li><a href="#" data-token="footer-link">News</a></li></ul>
  </nav>
  <address class="site-footer__address">
    <p><a href="tel:+39000" data-token="footer-link">+39 000</a></p>
    <p><a href="mailto:info@example.org" data-token="footer-link">info@example.org</a></p>
    <p>Main road 1</p>
  </address>
  <div class="site-footer__bottom">
    <p data-token="footer-muted">2027 Club</p>
  </div>
</div></footer>
</body></html>
"""

# The parts whose colours follow the scheme of a club in every theme.
CLUB_SAMPLE = """
<html><body><main>
  <p><a href="#">Read more</a></p>
  <a href="#" class="btn btn-primary">Join</a>
  <a href="#" class="btn btn--primary">Send</a>
  <a href="#" class="btn btn-outline">Details</a>
</main></body></html>
"""
FIELDS = ("primary", "secondary", "accent")
PAPER = {
    "surface": "#FFFFFF",
    "surface_alt": "#F9FAFB",
    "text_primary": "#111827",
    "text_muted": "#6B7280",
}

# In these the copyright line has the colour of the other texts of the footer.
PLAIN_COPYRIGHT = ("velocity", "clubs", "tricolore")

every_theme = pytest.mark.parametrize("slug", LEGACY)
every_mode = pytest.mark.parametrize("mode", MODES)
every_state = pytest.mark.parametrize("state", STATES, ids=str)


def name_of(element):
    names = " ".join([element.name, *element.get("class", [])])
    return f"{names} {element.get_text(' ', strip=True)[:20]!r}"


def with_text(page):
    for element in page.soup.body.find_all(True):
        if any(text.strip() for text in element.find_all(string=True, recursive=False)):
            yield element


def unreadable(page):
    found = []
    for element in with_text(page):
        ratio, colour, background = page.text_contrast(element)
        if ratio < TEXT_MINIMUM:
            found.append(f"{name_of(element)}: {colour} on {background}, {ratio:.2f}")
    return "\n".join(found)


def faint_outlines(page):
    found = []
    for element in page.soup.select("a, button, input"):
        ratio = page.focus_contrast(element)
        if ratio < UI_MINIMUM:
            found.append(f"{name_of(element)}: {ratio:.2f}")
    return "\n".join(found)


def club(scheme):
    """What a page gets from the colour scheme of a club."""
    active = resolver.ActiveTheme(
        registry.installed().themes["zen"], None, scheme, is_dark=False
    )
    return active.scheme_css


@every_theme
@every_mode
@every_state
def test_every_text_is_readable(slug, mode, state):
    assert unreadable(Page(slug, mode, SAMPLE, state)) == ""


@every_theme
@every_mode
def test_the_focus_outline_is_visible_everywhere(slug, mode):
    assert faint_outlines(Page(slug, mode, SAMPLE, "focus")) == ""


@every_theme
@every_state
@pytest.mark.parametrize("scheme", SAMPLE_SCHEMES.values(), ids=SAMPLE_SCHEMES)
def test_buttons_and_links_are_readable_with_the_club_colours(slug, state, scheme):
    mode, colours = scheme
    page = Page(slug, mode, CLUB_SAMPLE, state, club=club(colours))

    assert unreadable(page) == ""


@every_theme
def test_the_club_colours_replace_those_of_the_theme(slug):
    """A club that chooses its colours must not find those of the theme left."""
    own, other = (
        Page(slug, "light", CLUB_SAMPLE, club=club(dict.fromkeys(FIELDS, colour) | PAPER))
        for colour in ("#1E40AF", "#9D174D")
    )
    for first, second in zip(own.soup.find_all("a"), other.soup.find_all("a")):
        assert own.text_contrast(first)[1:] != other.text_contrast(second)[1:]


def tokens_of(page):
    """The colour on the page and the name of its token."""
    for element in page.soup.select("[data-token]"):
        yield element, element["data-token"], page.text_contrast(element)[1]
    for element in page.soup.select("[data-fill]"):
        for background in page.backgrounds(element):
            yield element, element["data-fill"], to_hex(background)


@every_theme
def test_the_stylesheet_has_the_colours_of_the_manifest(slug):
    """Until the theme moves to the common stylesheet, its values are in two places."""
    theme = registry.installed().themes[slug]
    wrong = []
    for mode in theme.modes:
        values = theme.values(mode)
        for state in (None, "hover"):
            for element, token, colour in tokens_of(Page(slug, mode, SAMPLE, state)):
                if token == "footer-muted" and slug in PLAIN_COPYRIGHT:
                    token = "footer-fg"
                if state and token in ("link", "action", "on-action"):
                    token += "-hover"
                elif state:
                    continue
                if colour != values[token].upper():
                    wrong.append(f"{mode} {token} {values[token]}: {colour} in {name_of(element)}")
        focus = Page(slug, mode, SAMPLE, "focus")
        link = focus.soup.select_one("a[data-token=link]")
        outline = focus.property(link, "outline", "outline-color")
        if to_hex(colours(outline)[0]) != values["focus"].upper():
            wrong.append(f"{mode} focus {values['focus']}: {outline}")
    assert "\n".join(wrong) == ""


@every_theme
def test_no_known_failure_is_left(slug):
    assert registry.installed().themes[slug].known_contrast == ()
