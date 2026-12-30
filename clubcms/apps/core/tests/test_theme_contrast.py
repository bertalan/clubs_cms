"""
The colours that the stylesheets of the themes really give to a page.

``check_theme`` measures the values of a manifest. Here is the other half: the
stylesheets use the values of the manifest, and every text and every focus outline of
a sample page is easy to see, in light and in dark mode.
"""

import pytest

from apps.core.theming import registry, resolver
from apps.core.theming.colour import TEXT_MINIMUM, UI_MINIMUM, contrast
from apps.core.theming.contract import SAMPLE_SCHEMES

from .css_page import Page, colours, over, parse, to_hex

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

FIELDS_SAMPLE = """
<html><body><main>
  <form class="register-form"><input type="text"><select></select></form>
  <form class="page-contact__form"><div class="page-contact__field">
    <input type="email" class="page-contact__input">
    <textarea class="page-contact__textarea"></textarea>
  </div></form>
  <form class="page-newsletter__form"><div class="page-newsletter__field">
    <input type="email" class="page-newsletter__input">
  </div></form>
  <div class="auth-card"><div class="form-group"><input type="password"></div></div>
  <form class="block-card"><div class="form-group">
    <input type="text" class="form-input">
    <select class="form-select"></select>
    <textarea class="form-textarea"></textarea>
  </div></form>
  <section class="block-newsletter-signup" data-bg="primary">
    <form class="block-newsletter-signup__form">
      <input type="email" class="block-newsletter-signup__input">
    </form>
  </section>
  <form class="search-form"><div class="search-form__row">
    <div class="search-form__input-wrap"><input type="search" class="search-form__input"></div>
  </div></form>
  <div class="search-results__per-page"><select></select></div>

  <a href="#" class="home-partners__card"><p>Garage one</p></a>
  <article class="place-card">
    <h3 class="place-card__title"><a href="#" class="place-card__link">Old bridge</a></h3>
  </article>
  <a href="#" class="submit-type-card"><h2>News article</h2></a>
  <article class="contribution-card contribution-card--approved">
    <a href="#" class="contribution-card__link"><h2>My first ride</h2></a>
  </article>
</main></body></html>
"""
# Fields have their border on themselves, but the search has it around field and button.
CONTROLS = "input:not(.search-form__input), select, textarea, .search-form__input-wrap"
# Cards that are one link, and nothing but the border says so.
CARDS = ".home-partners__card, .place-card, .submit-type-card, .contribution-card"

# Colours that say how something is. They do not follow the scheme of a club.
STATES_SAMPLE = """
<html><body><main>
  <div class="message message--success">Saved.</div>
  <div class="message message--info">You already have a request.</div>
  <div class="message message--warning">Your card is about to expire.</div>
  <div class="message message--error">The card was refused.</div>
  <div class="request-banner request-banner--approved">
    <p class="request-banner__text">Approved.</p>
    <a href="#" class="request-banner__link">Details</a>
  </div>

  <article class="page-event-detail"><div class="page-event-detail__sidebar">
    <span class="page-event-detail__status" data-status="open">Open</span>
    <span class="page-event-detail__status" data-status="closed">Closed</span>
  </div></article>
  <form class="interest-section__form">
    <button class="interest-section__btn interest-section__btn--remove">Remove</button>
  </form>
  <form class="comments-section__delete-form">
    <button class="comments-section__delete-btn">Delete</button>
  </form>
  <article class="aid-card aid-card--federated">
    <div class="aid-card__source-badge">Another club</div>
  </article>
  <div class="page-route-detail__info">
    <span class="page-route-detail__difficulty" data-level="easy">Easy</span>
    <span class="page-route-detail__difficulty" data-level="hard">Hard</span>
  </div>

  <div class="page-registrations">
    <span class="badge badge--confirmed">Confirmed</span>
    <span class="badge badge--cancelled">Cancelled</span>
    <span class="badge badge--pending">Pending</span>
    <button class="btn btn--danger">Cancel</button>
  </div>
  <form class="register-form">
    <label class="form-label">Name <span class="form-required">*</span></label>
    <ul class="form-errors"><li>Write your name.</li></ul>
    <div class="register-pricing__row register-pricing__row--discount">- 5 euro</div>
  </form>
  <div class="form-group">
    <label>Name <span class="required">*</span></label>
    <span class="form-error">Write your name.</span>
  </div>
  <div class="page-contact__success"><h2>Thank you</h2><p>We have your message.</p></div>
  <div class="page-contact__form-errors"><p>Something is missing.</p></div>
  <div class="page-contact__field"><span class="page-contact__error">Write it.</span></div>
  <div class="page-newsletter__form-errors"><p>Something is missing.</p></div>
  <div class="page-privacy__alert"><p>This cannot be undone.</p></div>
</main></body></html>
"""

# The pictures of the partners change colour from one to the next.
HOME_PARTNER = """
  <a href="#" class="home-partners__card">
    <div class="home-partners__card-visual"><span class="home-partners__card-initial">G</span></div>
    <p class="home-partners__card-name">Garage</p>
    <p class="home-partners__card-category">Garages</p>
  </a>
"""
PARTNER = """
  <article class="partner-card"><div class="partner-card__visual">
    <a href="#" class="partner-card__visual-link" tabindex="-1"><span class="partner-card__initial">G</span></a>
    <span class="partner-card__ribbon">Garages</span>
  </div></article>
"""
# The parts whose colours follow the scheme of a club in every theme.
CLUB_SAMPLE = """
<html><body>
<nav class="site-nav"><div class="container">
  <a class="site-nav__logo" href="#"><span class="site-nav__logo-text">Club</span></a>
  <button class="site-nav__toggle">Menu</button>
  <div class="site-nav__links">
    <a href="#">News</a>
    <a href="#" class="active">Events</a>
    <div class="site-nav__dropdown">
      <button class="site-nav__dropdown-toggle">About us</button>
      <ul class="site-nav__dropdown-menu"><li><a href="#">Board</a></li></ul>
    </div>
    <button class="site-nav__search-toggle">Search</button>
    <div class="site-nav__lang">
      <button class="site-nav__lang-toggle">EN</button>
      <ul class="site-nav__lang-menu"><li>
        <a href="#" class="site-nav__lang-link">Italiano</a>
        <a href="#" class="site-nav__lang-link active">English</a>
      </li></ul>
    </div>
    <div class="site-nav__user">
      <button class="site-nav__dropdown-toggle site-nav__user-toggle">Marta</button>
      <a href="#" class="site-nav__login">Log in</a>
      <a href="#" class="site-nav__cta">Join</a>
    </div>
  </div>
</div></nav>
<main>
  <p><a href="#">Read more</a></p>
  <a href="#" class="btn btn-primary">Join</a>
  <a href="#" class="btn btn--primary">Send</a>
  <a href="#" class="btn btn-outline">Details</a>
  <div class="home-partners__grid">{home_partners}</div>
  <div class="partners">{partners}</div>
  <section class="block-cta" data-style="primary"><h2 class="block-cta__title">Join</h2></section>
  <section class="block-cta" data-style="gradient"><h2 class="block-cta__title">Join</h2></section>
  <section class="block-newsletter-signup" data-bg="primary"><h3>Our letter</h3>
    <form class="block-newsletter-signup__form">
      <input type="email" class="block-newsletter-signup__input">
      <button class="block-newsletter-signup__btn btn btn-primary">Subscribe</button>
    </form>
  </section>
  <div class="page-registrations"><table class="page-registrations__table data-table">
    <thead><tr><th>Event</th></tr></thead>
  </table></div>
  <div class="page-profile__header"><div class="page-profile__info">
    <h1 class="page-profile__name">Marta</h1>
    <p class="page-profile__member-since">Member since 2019</p>
  </div></div>
  <nav class="breadcrumbs"><a href="#" class="breadcrumbs__link"><span>Home</span></a></nav>
  <section class="page-home__spotlight-cta"><div class="page-home__spotlight-cta-inner">
    <h2 class="page-home__spotlight-cta-title">Join us</h2>
    <div class="page-home__spotlight-cta-text"><p>Ride with us.</p></div>
    <a href="#" class="btn btn-primary page-home__spotlight-cta-button">Memberships</a>
  </div></section>
  <section class="block-section" data-bg="primary">
    <h2 class="block-section__title">Where we ride</h2><p>In the <a href="#">hills</a>.</p>
  </section>
  <section class="block-stats"><h2 class="block-stats__title">In numbers</h2>
    <div class="block-stats__item">
      <span class="block-stats__value">42</span><span class="block-stats__label">Members</span>
    </div>
  </section>
  <div class="page-contact__cta-card">
    <h3 class="page-contact__info-card-title">Become a member</h3>
    <p>Join our community.</p>
    <p class="page-contact__cta-price">50 euro</p>
  </div>
  <ul class="page-news-index__filter"><li>
    <a href="#" class="page-news-index__filter-link" data-active>All</a>
  </li></ul>
  <article class="membership-card">
    <div class="membership-card__header">
      <span class="membership-card__logo">Club</span>
      <span class="membership-card__type">Member</span>
    </div>
    <div class="membership-card__body">
      <p class="membership-card__member-name">Marta</p>
      <p class="membership-card__number">2024-001</p>
    </div>
  </article>
</main>
<footer class="site-footer"><div class="container">
  <div class="site-footer__col">
    <h3 class="site-footer__heading">Club</h3>
    <p class="site-footer__about">Since 1987.</p>
    <div class="site-footer__social"><a href="#">Photos</a></div>
    <div class="site-footer__feeds"><a href="#"><span>News</span></a></div>
  </div>
  <ul class="site-footer__list"><li><a href="#">News</a></li></ul>
  <address class="site-footer__address"><p><a href="#">+39 000</a></p><p>Main road</p></address>
  <div class="site-footer__bottom"><p>2027 Club</p></div>
</div></footer>
</body></html>
""".format(home_partners=6 * HOME_PARTNER, partners=4 * PARTNER)
# The photo is written in the page. The text is over a dark layer, whatever the style.
PHOTO_SAMPLE = """
<html><body><main class="page-about"><div class="page-about__main">
  <section class="block-cta" data-style="{style}" style="background-image: url('photo.jpg');">
    <h2 class="block-cta__title">Come along</h2>
    <div class="block-cta__text"><p>Every <a href="#">Sunday</a>.</p></div>
  </section>
</div></main></body></html>
"""
HERO_SAMPLE = """
<html><body><main>
  <section class="block-hero-banner">
    <img src="photo.jpg">
    <div class="block-hero-banner__overlay"><div class="block-hero-banner__content">
      <span class="block-hero-banner__badge">New</span>
      <h1 class="block-hero-banner__title">Come along</h1>
      <p class="block-hero-banner__subtitle">Every Sunday</p>
    </div></div>
  </section>
</main></body></html>
"""
LINKS = """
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
    for element in page.soup.select("a:not([tabindex='-1']), button, input"):
        ratio = page.focus_contrast(element)
        if ratio < UI_MINIMUM:
            found.append(f"{name_of(element)}: {ratio:.2f}")
    return "\n".join(found)


def faint_borders(page, selector):
    found = []
    for element in page.soup.select(selector):
        ratio = page.border_contrast(element)
        if ratio < UI_MINIMUM:
            found.append(f"{name_of(element)}: {ratio:.2f}")
    return "\n".join(found)


def club(slug, mode, scheme):
    """
    What a page gets from the colour scheme of a club.

    The grey text is left out: the pages use it as the club writes it.
    """
    theme = registry.installed().themes[slug]
    if "text_primary" in scheme:
        scheme = scheme | {"text_muted": scheme["text_primary"]}
    active = resolver.ActiveTheme(theme, None, scheme, is_dark=mode == "dark")
    return active.scheme_css


@every_theme
@every_mode
@every_state
def test_every_text_is_readable(slug, mode, state):
    assert unreadable(Page(slug, mode, SAMPLE, state)) == ""
    assert unreadable(Page(slug, mode, CLUB_SAMPLE, state)) == ""


@every_theme
@every_mode
def test_the_focus_outline_is_visible_everywhere(slug, mode):
    assert faint_outlines(Page(slug, mode, SAMPLE, "focus")) == ""
    assert faint_outlines(Page(slug, mode, CLUB_SAMPLE, "focus")) == ""


@every_theme
@every_mode
@pytest.mark.parametrize("state", (None, "hover"), ids=str)
def test_the_colours_of_a_state_are_readable(slug, mode, state):
    assert unreadable(Page(slug, mode, STATES_SAMPLE, state)) == ""


@every_theme
@every_mode
def test_the_border_of_a_field_is_visible(slug, mode):
    assert faint_borders(Page(slug, mode, FIELDS_SAMPLE), CONTROLS) == ""


@every_theme
@every_mode
@pytest.mark.parametrize("state", (None, "hover"), ids=str)
def test_the_border_of_a_card_that_is_a_link_is_visible(slug, mode, state):
    assert faint_borders(Page(slug, mode, FIELDS_SAMPLE, state), CARDS) == ""


every_scheme = pytest.mark.parametrize("scheme", SAMPLE_SCHEMES.values(), ids=SAMPLE_SCHEMES)


@every_theme
@every_state
@every_scheme
def test_a_page_is_readable_with_the_club_colours(slug, state, scheme):
    mode, colours = scheme
    page = Page(slug, mode, CLUB_SAMPLE, state, club=club(slug, mode, colours))

    assert unreadable(page) == ""


@every_theme
@every_scheme
def test_the_borders_and_the_focus_are_visible_with_the_club_colours(slug, scheme):
    mode, colours = scheme
    variables = club(slug, mode, colours)

    fields = Page(slug, mode, FIELDS_SAMPLE, club=variables)
    focus = Page(slug, mode, CLUB_SAMPLE, "focus", club=variables)

    assert faint_borders(fields, f"{CONTROLS}, {CARDS}") == ""
    assert faint_outlines(focus) == ""


@every_theme
@every_mode
@pytest.mark.parametrize("style", ("default", "primary", "dark", "light", "gradient", "image"))
def test_a_call_to_action_is_readable_on_any_photo(slug, mode, style):
    page = Page(slug, mode, PHOTO_SAMPLE.format(style=style))
    section = page.soup.section
    veil = colours(page.property(section, "box-shadow"))[0]

    for element in section.select("h2, p, a"):
        for photo in ("#FFFFFF", "#000000"):
            behind = over(veil, parse(photo))
            text = to_hex(over(page.texts(element)[0], behind))
            assert contrast(text, to_hex(behind)) >= TEXT_MINIMUM, name_of(element)


@every_theme
@every_scheme
def test_the_veil_of_a_hero_suits_its_text_with_the_club_colours(slug, scheme):
    """How much of the photo is left is up to the theme, but not on which side the text is."""
    mode, own = scheme
    page = Page(slug, mode, HERO_SAMPLE, club=club(slug, mode, own))
    veil = page.property(page.soup.select_one(".block-hero-banner__overlay"), "background")

    for element in page.soup.select("h1, p"):
        for colour in colours(veil):
            text = to_hex(over(page.texts(element)[0], colour))
            assert contrast(text, to_hex(colour)) >= TEXT_MINIMUM, name_of(element)


@every_theme
def test_a_photo_in_a_text_keeps_its_proportions(slug):
    """The page writes the real size of a photo, and a phone makes it narrower."""
    page = Page(slug, "light", '<p><img class="richtext-image" width="800" height="534"></p>')

    assert page.property(page.soup.img, "height") == "auto"


@every_theme
def test_the_club_colours_replace_those_of_the_theme(slug):
    """A club that chooses its colours must not find those of the theme left."""
    own, other = (
        Page(slug, "light", LINKS, club=club(slug, "light", dict.fromkeys(FIELDS, colour) | PAPER))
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
