"""
The colours that the stylesheets of the themes really give to a page.

``check_theme`` measures the values of a manifest. Here is the other half: the
stylesheets use the values of the manifest, and every text and every focus outline of
a sample page is easy to see, in light and in dark mode.
"""

import re

import pytest

from apps.core.theming import registry, resolver
from apps.core.theming.colour import TEXT_MINIMUM, UI_MINIMUM, contrast
from apps.core.theming.contract import SAMPLE_SCHEMES

from .css_page import BLACK, WHITE, Page, colours, over, parse, ratio, to_hex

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
  <div class="block-alert" data-type="info"><p>Bring <a href="#">your card</a>.</p>
    <button type="button" class="block-alert__dismiss" aria-label="Close">×</button></div>
  <div class="block-alert" data-type="success"><p>Bring <a href="#">your card</a>.</p>
    <button type="button" class="block-alert__dismiss" aria-label="Close">×</button></div>
  <div class="block-alert" data-type="warning"><p>Bring <a href="#">your card</a>.</p>
    <button type="button" class="block-alert__dismiss" aria-label="Close">×</button></div>
  <div class="block-alert" data-type="danger"><p>Bring <a href="#">your card</a>.</p>
    <button type="button" class="block-alert__dismiss" aria-label="Close">×</button></div>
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
    <p class="membership-card__value">2027-001</p>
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
    <div class="theme-switcher">
      <label class="theme-switcher__label"><i class="theme-switcher__icon"></i><span>Theme</span></label>
      <span class="theme-switcher__select-wrapper">
        <select class="theme-switcher__select"><option>Velocity</option></select>
      </span>
    </div>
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
  <div class="translation-notice message message--info">
    <p>This page is not available in English yet.</p>
    <p><span class="hidden-email"><a href="/">Ask the staff to translate this page</a></span></p>
  </div>
  <div class="alert alert-success">Saved.</div>
  <div class="alert alert-info">You already have a request.</div>
  <div class="alert alert-warning">Your card is about to expire.</div>
  <div class="alert alert-danger">The card was refused.</div>
  <div class="request-banner request-banner--approved">
    <p class="request-banner__text">Approved.</p>
    <a href="#" class="request-banner__link">Details</a>
  </div>
  <div class="request-banner request-banner--rejected">
    <p class="request-banner__text">Not approved.</p>
    <p class="request-banner__reason">The card is already active.</p>
    <p class="request-banner__meta">30 December</p>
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
    <h3 class="aid-card__name">Another club</h3>
    <p class="aid-card__notes">3 members available in the Bergamo area</p>
    <div class="aid-card__actions"><a href="/" class="btn btn-secondary btn--sm">Ask for help</a></div>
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
    <button class="field-help-btn">?</button>
    <span class="form-error">Write your name.</span>
  </div>
  <div class="page-contact__success"><h2>Thank you</h2><p>We have your message.</p></div>
  <div class="page-contact__field"><span class="page-contact__error">Write it.</span></div>
  <div class="alert alert-error form-errors-box"><p>Correct this:</p><ul><li><a href="#">Name</a></li></ul></div>
  <div class="page-newsletter__field"><span class="page-newsletter__error">Write it.</span></div>
  <div class="newsletter-detail__body"><p>The text of an email.
    <span class="hidden-email"><a href="#">Show the email</a></span></p></div>
  <div class="auth-card"><p class="auth-subtitle">Write to <a href="#">us</a></p>
    <span class="badge badge--success">Verified</span> <span class="badge badge--warning">Unverified</span>
    <span class="badge badge--muted">Primary</span></div>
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
    <a href="#" class="btn btn-primary page-contact__cta-btn">Join</a>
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
      <p class="membership-card__warning">
        <strong class="membership-card__warning-word">Expired</strong> Not valid.</p>
      <dl class="membership-card__data">
        <div class="membership-card__item"><dt class="membership-card__label">Number</dt>
          <dd class="membership-card__value">2024-001</dd></div>
      </dl>
    </div>
    <div class="membership-card__codes"><figure class="membership-card__code">
      <figcaption class="membership-card__caption">Scan it.</figcaption>
    </figure></div>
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
# The whole menu, with everything open, as in includes/navbar.html.
MENU_SAMPLE = """
<html><body><header><nav class="site-nav"><div class="container">
  <a class="site-nav__logo" href="#"><span class="site-nav__logo-text">Club</span></a>
  <button class="site-nav__toggle">Menu</button>
  <div class="site-nav__links open">
    <div class="site-nav__dropdown open">
      <button class="site-nav__dropdown-toggle" aria-expanded="true">
        About us<span class="site-nav__dropdown-arrow"></span>
      </button>
      <ul class="site-nav__dropdown-menu">
        <li><a href="#">Board</a></li>
        <li><a href="#" aria-current="page">Partners</a></li>
      </ul>
    </div>
    <a href="#">News</a>
    <a href="#" class="active" aria-current="page">Events</a>
    <div class="site-nav__search open">
      <button class="site-nav__search-toggle">Search</button>
      <form class="site-nav__search-form">
        <input type="search" class="site-nav__search-input">
        <button class="site-nav__search-submit"><svg></svg></button>
      </form>
    </div>
    <div class="site-nav__user">
      <div class="site-nav__dropdown open">
        <button class="site-nav__dropdown-toggle site-nav__user-toggle" aria-expanded="true">
          <span class="site-nav__user-icon">&#9679;</span>
          <span class="site-nav__user-name">Marta</span>
          <span class="site-nav__dropdown-arrow"></span>
        </button>
        <ul class="site-nav__dropdown-menu site-nav__user-menu">
          <li><a href="#">My profile</a></li>
          <li><a href="#">Log out</a></li>
        </ul>
      </div>
      <a href="#" class="site-nav__cta">Log in</a>
    </div>
    <nav class="site-nav__lang open">
      <button class="site-nav__lang-toggle" aria-expanded="true">
        EN<span class="site-nav__dropdown-arrow"></span>
      </button>
      <ul class="site-nav__lang-menu">
        <li><a href="#" class="site-nav__lang-link active" aria-current="true">English</a></li>
        <li><a href="#" class="site-nav__lang-link">Italiano</a></li>
      </ul>
    </nav>
  </div>
</div></nav></header></body></html>
"""
# The last width with the menu behind a button, and the first one without.
MENU_WIDTHS = (1023, 1024)
PHOTO_SAMPLE = """
<html><body><main class="page-about"><div class="page-about__main">
  <section class="block-cta" data-style="{style}" style="background-image: url('photo.jpg');">
    <h2 class="block-cta__title">Come along</h2>
    <div class="block-cta__text"><p>Every <a href="#">Sunday</a>.</p></div>
  </section>
</div></main></body></html>
"""
CALL_STYLES = ("default", "primary", "dark", "light", "gradient", "image")
CALLS_SAMPLE = "<html><body><main>{}</main></body></html>".format(
    "".join(
        f"""<section class="block-cta" data-style="{style}"{photo}><div class="container">
          <a href="#" class="btn btn-primary">{style}{" on a photo" if photo else ""}</a>
        </div></section>"""
        for style in CALL_STYLES
        for photo in ("", """ style="background-image: url('photo.jpg');" """)
    )
)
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
# What stands on the page or on a card, and a theme may take for always dark.
LISTS_SAMPLE = """
<html><body><main>
  <a href="#" class="btn btn-secondary">All events</a>
  <section class="page-home__hero block-hero-banner"><div class="block-hero-banner__overlay">
    <div class="block-hero-banner__content page-home__hero-panel">
      <a href="#" class="btn btn-secondary">Events</a>
      <a href="#" class="btn btn-outline-light">Events</a>
    </div>
  </div></section>
  <section class="home-events">
    <a href="#" class="home-events__viewall">All events</a>
    <article class="home-events__card">
      <h3 class="home-events__card-title"><a href="#">Lake tour</a></h3>
      <p class="home-events__card-text">Two days.</p>
    </article>
  </section>
  <section class="home-partners">
    <a href="#" class="home-partners__viewall">All partners</a>
  </section>
  <section class="page-home__spotlight">
    <div class="page-home__spotlight-copy"><div class="page-home__spotlight-copy-inner">
      <div class="page-home__spotlight-copy-text"><h2>Welcome</h2><p>Ride with us.</p></div>
    </div></div>
    <div class="page-home__spotlight-stats"><div class="page-home__spotlight-stat">
      <span class="page-home__spotlight-stat-value">42</span>
      <span class="page-home__spotlight-stat-label">Members</span>
    </div></div>
  </section>
  <article class="block-card"><div class="block-card__body">
    <h3 class="block-card__title">Garage</h3><p class="block-card__text">Open on Tuesday.</p>
    <a href="#" class="block-card__link">More</a>
  </div></article>
  <div class="block-tabs"><div class="block-tabs__nav">
    <button class="block-tabs__tab active">One</button><button class="block-tabs__tab">Two</button>
  </div><div class="block-tabs__panel"><p>Text</p></div></div>
  <div class="page-card__content">
    <p class="page-card__note">The PDF says the same.</p>
    <section class="page-card__contacts">
      <h2 class="page-card__contacts-title">Club contacts</h2>
      <address>Via Roma 1 <a href="#">info@example.com</a></address>
    </section>
  </div>
  <div class="pricing-card"><span class="pricing-card__badge">Your plan</span>
    <h3 class="pricing-card__name">Standard</h3>
    <p class="pricing-card__price">50 euro</p>
    <ul class="pricing-card__features"><li>Vote</li></ul>
    <a href="#" class="btn btn-outline">Choose</a>
  </div>
  <div class="page-events">
    <div class="page-events__toggle">
      <a href="#" class="btn btn-secondary" data-active>Upcoming</a>
      <a href="#" class="btn btn-secondary">Past</a>
    </div>
    <article class="event-card">
      <span class="event-card__badge" data-variant="past">Past</span>
      <h2 class="event-card__title"><a href="#">Lake tour</a></h2>
      <p class="event-card__meta">14 March</p>
    </article>
  </div>
  <article class="page-event-detail">
    <a href="#" class="page-event-detail__my-regs-link">My registrations</a>
  </article>
  <article class="news-card">
    <h2 class="news-card__title"><a href="#">Season opener</a></h2>
    <p class="news-card__excerpt">Back on the road.</p>
  </article>
  <nav class="page-news-detail__nav"><a href="#" class="page-news-detail__nav-link">
    <span class="page-news-detail__nav-label">Next</span>
    <span class="page-news-detail__nav-title">Lands of Pisa</span>
  </a></nav>
  <div class="page-gallery"><a href="#" class="page-gallery__back-link">All albums</a>
    <article class="album-card"><a href="#" class="album-card__link"><div class="album-card__content">
      <h2 class="album-card__title">Rally</h2><span class="album-card__count">12 photos</span>
    </div></a></article>
    <div class="photo-grid" data-lightbox><figure class="photo-grid__item">
      <a href="#" class="photo-grid__frame"></a>
      <figcaption class="photo-grid__caption">The bends of the pass</figcaption>
    </figure></div>
  </div>
  <article class="page-card"><div class="page-card__content">
    <span class="badge badge--success">Active</span>
    <span class="badge badge--warning">Expiring</span>
    <span class="badge badge--danger">Expired</span>
    <span class="badge badge--muted">Off</span>
  </div></article>

  <div class="page-search">
    <h1 class="page-search__title">Search</h1><p class="search-results__count">9 results</p>
    <nav class="search-form__tabs"><a href="#" class="search-form__tab">News</a></nav>
    <div class="search-geo">
      <button class="search-geo__btn">Near me</button>
      <button class="search-geo__btn search-geo__btn--active">Near me</button>
    </div>
    <article class="search-result">
      <span class="search-result__type search-result__type--page">Page</span>
      <h2 class="search-result__title"><a href="#">Lake tour</a></h2>
      <p class="search-result__excerpt">Two days.</p>
      <div class="search-result__meta"><span class="search-result__date">14 March</span></div>
    </article>
    <div class="search-results__empty"><p>Nothing found.</p></div>
  </div>

  <div class="page-my-events">
    <article class="page-my-events__card">
      <h2 class="page-my-events__card-title">
        <a href="#" class="page-my-events__card-link">Lake tour</a>
      </h2>
      <div class="page-my-events__card-meta"><time class="page-my-events__card-date">14 March</time></div>
      <button class="page-my-events__btn page-my-events__btn--outline">Remove</button>
    </article>
    <a href="#" class="page-my-events__pagination-link">Next</a>
    <p class="page-my-events__empty-text">Nothing yet.</p>
  </div>
  <a href="#" class="request-card"><div class="request-card__header">
    <h3 class="request-card__product">Standard</h3>
    <span class="request-card__date">30 December</span>
  </div><p class="request-card__notes">Five years on the road.</p></a>
  <div class="page-request-detail">
    <h1 class="page-request-detail__title">Request</h1>
    <p class="page-request-detail__subtitle">Standard</p>
    <ol class="request-stepper__list">
      <li class="request-stepper__step request-stepper__step--done">
        <span class="request-stepper__label">Sent</span></li>
      <li class="request-stepper__step"><span class="request-stepper__label">Read</span></li>
    </ol>
    <div class="request-detail-card">
      <h3 class="request-detail-card__product-name">Standard</h3>
      <dl><div class="request-detail-info__row"><dt>Status</dt><dd>Sent</dd></div></dl>
    </div>
  </div>
  <a href="#" class="contribution-card__link"><h2 class="contribution-card__title">My ride</h2>
    <p class="contribution-card__excerpt">It rained.</p></a>
  <div class="empty-state"><p class="empty-state__text">Nothing yet.</p></div>
  <div class="page-notification-prefs">
    <p class="page-notification-prefs__subtitle">Choose.</p>
    <fieldset class="page-notification-prefs__fieldset">
      <legend class="page-notification-prefs__legend">Channels</legend>
    </fieldset>
  </div>
  <div class="page-notification-history"><div class="page-notification-history__content">
    <h2 class="page-notification-history__item-title">Reminder</h2>
    <p class="page-notification-history__body">On Sunday.</p>
  </div></div>
  <code class="page-payment__iban">IT60 X054</code>
  <div class="page-payment__alert alert-success">Paid.</div>
  <div class="page-payment__alert alert-warning">Not yet.</div>
  <div class="page-payment__alert alert-info">By bank transfer.</div>
  <div class="block-route"><div class="block-route__meta">
    <span class="block-route__difficulty" data-level="easy">Easy</span>
    <span class="block-route__difficulty" data-level="moderate">Moderate</span>
    <span class="block-route__difficulty" data-level="challenging">Challenging</span>
    <span class="block-route__difficulty" data-level="expert">Expert</span>
    <div class="block-route__waypoint"><span class="block-route__waypoint-name">Stelvio
      <span class="block-route__waypoint-type">Photo spot</span></span></div>
  </div></div>
  <a href="#" class="helper-detail__call-btn helper-detail__call-btn--emergency">Call</a>
</main></body></html>
"""
SLIDER_SAMPLE = """
<html><body><main>
  <section class="block-hero-slider">
    <div class="block-hero-slider__slide active">
      <img src="photo.jpg"><div class="block-hero-slider__overlay"></div>
    </div>
    <div class="block-hero-slider__controls">
      <button class="block-hero-slider__pause"></button>
      <div class="block-hero-slider__dots">
        <button class="block-hero-slider__dot active"></button>
        <button class="block-hero-slider__dot"></button>
      </div>
    </div>
    <div class="block-hero-slider__arrows">
      <button class="block-hero-slider__arrow"></button>
    </div>
  </section>
</main></body></html>
"""
HERO_BUTTONS = "".join(
    f"""
  <section class="block-hero-{hero}"><div class="block-hero-{hero}__content">
    <a href="#" class="btn btn-primary">Join</a>
    <a href="#" class="btn btn-secondary">Events</a>
    <a href="#" class="btn btn-outline-light">Photos</a>
  </div></section>"""
    for hero in ("slider", "banner", "video", "countdown")
)
ANIMATIONS = """
  <div class="block-gallery"><div class="photo-grid"><figure class="photo-grid__item">
    <div class="photo-grid__frame">
      <img class="photo-grid__image" src="photo.jpg">
      <button class="block-hero-slider__pause animation__button"></button>
    </div>
    <figcaption class="photo-grid__caption">A wheel</figcaption>
  </figure></div></div>
  <figure class="block-image">
    <span class="animation"><img src="photo.jpg">
      <button class="block-hero-slider__pause animation__button"></button></span>
    <figcaption class="block-image__caption">A wheel</figcaption>
  </figure>"""
LINKS = """
<html><body><main>
  <p><a href="#">Read more</a></p>
  <a href="#" class="btn btn-primary">Join</a>
  <a href="#" class="btn btn--primary">Send</a>
  <a href="#" class="btn btn-outline">Details</a>
</main></body></html>
"""
# Nothing but the border says that they are buttons.
OUTLINED = """
<html><body><main>
  <a href="#" class="btn btn-outline">Details</a>
  <a href="#" class="btn btn--outline">Details</a>
  <a href="#" class="btn btn-secondary">Details</a>
  <div class="pricing-card"><a href="#" class="btn btn-outline">Details</a></div>
  <div class="page-requests__actions"><a href="#" class="btn btn--outline">Back</a></div>
  <article class="page-my-events__card">
    <button class="page-my-events__btn page-my-events__btn--outline">Remove</button>
  </article>
</main></body></html>
"""
# The main buttons, in the boxes that they have on the pages.
MAIN_BUTTONS = """
<html><body>
<nav class="site-nav"><div class="site-nav__links"><div class="site-nav__user">
  <a href="#" class="site-nav__cta">Log in</a>
</div></div></nav>
<main>
  <a href="#" class="btn btn-primary">Send</a>
  <div class="auth-card"><button class="btn btn--primary btn-block">Log in</button></div>
  <aside class="page-event-detail__info-card"><a href="#" class="btn btn-primary">Register now</a></aside>
  <article class="event-card"><a href="#" class="event-card__cta">Register</a></article>
  <section class="page-membership-plans"><div class="pricing-grid">
    <div class="pricing-card"><a href="#" class="btn btn-primary btn-block">Sign up</a></div>
    <div class="pricing-card"><a href="#" class="btn btn-primary btn-block">Sign up</a></div>
    <div class="pricing-card"><a href="#" class="btn btn-primary btn-block">Sign up</a></div>
  </div></section>
</main></body></html>
"""
# The smaller full buttons: the menu, the chosen filter of a list, an event, the emergency.
SMALL_BUTTONS = """
<html><body>
<nav class="site-nav"><div class="site-nav__links"><div class="site-nav__user">
  <a href="#" class="site-nav__cta">Log in</a>
</div></div></nav>
<main>
  <nav class="page-events"><a href="#" class="page-events__filter-link" data-active>All</a></nav>
  <nav class="page-news-index"><a href="#" class="page-news-index__filter-link" data-active>All</a></nav>
  <nav class="page-partners"><a href="#" class="page-partners__filter-link" data-active>All</a></nav>
  <article class="event-card"><a href="#" class="event-card__cta">Register</a></article>
  <div class="helper-detail__emergency">
    <a href="tel:112" class="helper-detail__call-btn helper-detail__call-btn--emergency">112</a>
  </div>
</main></body></html>
"""
FILTERS = ".page-events__filter-link, .page-news-index__filter-link, .page-partners__filter-link"
# Clubs is made for a dark page and its red button has no other edge there, by choice of
# the project: on a card it stays just under the minimum.
WITHOUT_AN_EDGE = {"clubs": 2.98}
# In these the button of the menu and the one of the list of events are main buttons too.
LINKS_AS_MAIN_BUTTONS = ("velocity", "heritage")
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
    for element in page.soup.select("a:not([tabindex='-1']), button, input, select"):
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


def edge(page, button, around=None):
    """Of the button or of its border, on what is around it: the easier to see of the two."""
    border = colours(page.with_own_colour(button, "border", "border-color"))
    return min(
        max(
            ratio(one, outside)
            for one in [*page.backgrounds(button), *(over(line, outside) for line in border)]
        )
        for outside in around or page.backgrounds(button.parent)
    )


def hard_to_tell(page, selector):
    return "\n".join(
        f"{name_of(button)}: {ratio:.2f}"
        for button in page.soup.select(selector)
        if (ratio := edge(page, button)) < UI_MINIMUM
    )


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
    assert unreadable(Page(slug, mode, LISTS_SAMPLE, state)) == ""


@every_theme
@every_mode
def test_the_focus_outline_is_visible_everywhere(slug, mode):
    assert faint_outlines(Page(slug, mode, SAMPLE, "focus")) == ""
    assert faint_outlines(Page(slug, mode, CLUB_SAMPLE, "focus")) == ""


def faint_in_the_menu(page):
    """Its texts, the field of the search with what is written in it, arrows and icons."""
    field = ".site-nav__search-input"
    found = [unreadable(page), faint_borders(page, field)]
    for selector, minimum in (
        (field, TEXT_MINIMUM),
        (".site-nav__dropdown-arrow, .site-nav__search-submit svg", UI_MINIMUM),
    ):
        for element in page.soup.select(selector):
            ratio, colour, background = page.text_contrast(element)
            if ratio < minimum:
                found.append(f"{name_of(element)}: {colour} on {background}, {ratio:.2f}")
    return "\n".join(filter(None, found))


@every_theme
@every_mode
@every_state
@pytest.mark.parametrize("width", MENU_WIDTHS)
def test_every_part_of_the_menu_is_readable(slug, mode, state, width):
    """
    On a wide screen a submenu is a panel with its own ground. Behind the button of a
    phone it is on the ground of the menu, that can be dark where the panel is light.
    """
    page = Page(slug, mode, MENU_SAMPLE, state, width=width)

    assert faint_in_the_menu(page) == ""


@every_theme
@pytest.mark.parametrize("name", SAMPLE_SCHEMES)
@every_state
@pytest.mark.parametrize("width", MENU_WIDTHS)
def test_every_part_of_the_menu_is_readable_with_the_colours_of_a_club(slug, name, state, width):
    mode, own = SAMPLE_SCHEMES[name]
    page = Page(slug, mode, MENU_SAMPLE, state, club=club(slug, mode, own), width=width)

    assert faint_in_the_menu(page) == ""


@every_theme
@every_mode
@pytest.mark.parametrize("width", MENU_WIDTHS)
def test_the_focus_mark_of_an_entry_is_inside_its_row(slug, mode, width):
    """A submenu with more entries than the screen can hold cuts what is out of it."""
    page = Page(slug, mode, MENU_SAMPLE, "focus", width=width)

    assert faint_outlines(page) == ""
    for entry in page.soup.select("ul a"):
        assert page.property(entry, "outline-offset") == "-3px"
        assert page.property(entry, "outline-color") == "currentColor"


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


@every_theme
@every_mode
@every_state
def test_the_border_of_an_outline_button_is_visible(slug, mode, state):
    page = Page(slug, mode, OUTLINED, state)

    assert faint_borders(page, ".btn, .page-my-events__btn") == ""


@every_theme
@every_state
def test_a_main_button_is_easy_to_tell_from_a_light_page(slug, state):
    page = Page(slug, "light", MAIN_BUTTONS, state)

    lowest = min(edge(page, button) for button in page.soup.select("main a, main button"))
    minimum = WITHOUT_AN_EDGE.get(slug, UI_MINIMUM)
    assert round(lowest, 2) >= minimum, hard_to_tell(page, "main a, main button")
    assert unreadable(page) == ""


@pytest.mark.parametrize("slug", LINKS_AS_MAIN_BUTTONS)
def test_the_buttons_of_the_menu_and_of_the_events_have_the_line_of_the_main_one(slug):
    page = Page(slug, "light", MAIN_BUTTONS)

    lines = {
        page.with_own_colour(page.soup.select_one(button), "border", "border-color").split()[-1]
        for button in ("main > .btn-primary", ".event-card__cta", ".site-nav__cta")
    }
    assert len(lines) == 1, lines


def small_buttons(slug):
    """Tricolore hides this link of the menu."""
    return "a:not(.site-nav__cta)" if slug == "tricolore" else "a"


@every_theme
@every_mode
@every_state
def test_a_small_button_is_easy_to_tell_from_what_is_around_it(slug, mode, state):
    page = Page(slug, mode, SMALL_BUTTONS, state)

    minimum = WITHOUT_AN_EDGE.get(slug, UI_MINIMUM) if mode == "light" else UI_MINIMUM
    lowest = min(edge(page, button) for button in page.soup.select(small_buttons(slug)))
    assert round(lowest, 2) >= minimum, hard_to_tell(page, small_buttons(slug))


@every_theme
@pytest.mark.parametrize("name", SAMPLE_SCHEMES)
@every_state
def test_a_small_button_is_not_lost_with_the_colours_of_a_club(slug, name, state):
    mode, own = SAMPLE_SCHEMES[name]
    page = Page(slug, mode, SMALL_BUTTONS, state, club=club(slug, mode, own))

    # The header of Clubs stays black, and its button has no line.
    buttons = "main a" if slug == "clubs" else small_buttons(slug)
    assert hard_to_tell(page, buttons) == ""


@pytest.mark.parametrize("slug", LINKS_AS_MAIN_BUTTONS)
def test_the_line_of_the_chosen_filter_is_as_thick_as_the_one_of_a_button(slug):
    """1px is its border, 1px is inside it. With the focus there is the halo of the focus."""
    page = Page(slug, "light", SMALL_BUTTONS)
    line = page.property(page.soup.select_one(".event-card__cta"), "border").split()[-1]

    for chosen in page.soup.select(FILTERS):
        assert page.property(chosen, "border-color") == line
        assert page.property(chosen, "box-shadow") == f"inset 0 0 0 1px {line}"

    focused = Page(slug, "light", SMALL_BUTTONS, "focus")
    for chosen in focused.soup.select(FILTERS):
        assert "inset" not in focused.property(chosen, "box-shadow")


@every_theme
@every_mode
def test_the_button_of_the_emergency_number_is_red(slug, mode):
    page = Page(slug, mode, SMALL_BUTTONS)
    [button] = page.soup.select(".helper-detail__call-btn")

    [(red, green, blue, _)] = page.fills(button)
    assert red > 3 * max(green, blue)


@every_theme
def test_the_edge_for_the_page_is_not_on_a_coloured_box(slug):
    """The button of the call to action of the home page has the line that it always had."""
    box = '<section class="page-home__spotlight-cta"><a href="#" class="btn btn-primary">Join</a></section>'
    page = Page(slug, "light", f"<html><body>{box}</body></html>")

    assert page.variable(page.soup.a, "--color-button-edge") is None
    assert page.property(page.soup.a, "border", "border-color")


@pytest.mark.parametrize("slug, known", WITHOUT_AN_EDGE.items())
def test_a_theme_without_an_edge_is_still_under_the_minimum(slug, known):
    """A theme that does better leaves the list."""
    page = Page(slug, "light", MAIN_BUTTONS)

    lowest = min(edge(page, button) for button in page.soup.select("main a, main button"))
    assert f"{lowest:.2f}" == str(known)


@pytest.mark.parametrize("slug", ("velocity", "heritage"))
def test_a_button_that_is_easy_to_see_has_no_line_around(slug):
    page = Page(slug, "light", MAIN_BUTTONS)

    for button in page.soup.select(".pricing-card a"):
        assert colours(page.property(button, "border", "border-color")) == page.fills(button)


@every_theme
def test_a_portrait_is_as_round_as_its_frame(slug):
    photo = '<div class="block-team-member__photo"><img src="a.jpg" width="300" height="300"></div>'
    page = Page(slug, "light", f"<html><body>{photo}</body></html>")

    assert page.property(page.soup.div, "border-radius") == "50%"
    assert page.property(page.soup.div, "overflow") == "hidden"
    assert page.property(page.soup.img, "width") == "100%"
    assert page.property(page.soup.img, "height") == "100%"
    assert page.property(page.soup.img, "object-fit") == "cover"


@every_theme
@every_mode
@every_state
def test_the_button_of_the_contacts_is_not_as_its_card(slug, mode, state):
    card = '<div class="page-contact__cta-card"><a href="#" class="{}">Join</a></div>'
    button = card.format("btn btn-primary page-contact__cta-btn")
    page = Page(slug, mode, f"<html><body>{button}</body></html>", state)

    assert page.fills(page.soup.a) != page.fills(page.soup.div)


@every_mode
def test_the_main_button_of_tricolore_is_not_white_on_white(mode):
    """White is for the green of a hero, as in its example."""
    page = Page("tricolore", mode, LINKS)
    hero = Page("tricolore", mode, f"<html><body><main>{HERO_BUTTONS}</main></body></html>")

    assert faint_borders(page, ".btn-primary, .btn--primary") == ""
    for button in hero.soup.select(".btn-primary"):
        assert hero.fills(button) == [WHITE]


every_scheme = pytest.mark.parametrize("scheme", SAMPLE_SCHEMES.values(), ids=SAMPLE_SCHEMES)


@every_theme
@every_state
@every_scheme
def test_a_page_is_readable_with_the_club_colours(slug, state, scheme):
    mode, colours = scheme
    variables = club(slug, mode, colours)

    for sample in (CLUB_SAMPLE, SAMPLE, STATES_SAMPLE, LISTS_SAMPLE):
        assert unreadable(Page(slug, mode, sample, state, club=variables)) == ""


@every_theme
@every_scheme
def test_the_borders_and_the_focus_are_visible_with_the_club_colours(slug, scheme):
    mode, colours = scheme
    variables = club(slug, mode, colours)

    fields = Page(slug, mode, FIELDS_SAMPLE, club=variables)
    focus = Page(slug, mode, CLUB_SAMPLE, "focus", club=variables)

    outlined = Page(slug, mode, OUTLINED, club=variables)

    assert faint_borders(fields, f"{CONTROLS}, {CARDS}") == ""
    assert faint_borders(outlined, ".btn, .page-my-events__btn") == ""
    assert faint_outlines(focus) == ""


MESSAGES = ".message, .alert, .page-payment__alert"


# The theme clubs is dark in both modes.
@pytest.mark.parametrize("slug, mode", [*((slug, "dark") for slug in LEGACY), ("clubs", "light")])
def test_a_message_is_dark_on_a_dark_page(slug, mode):
    """A white box in the middle of a dark page dazzles."""
    page = Page(slug, mode, STATES_SAMPLE)
    boxes = page.soup.select(MESSAGES)

    assert boxes
    for box in boxes:
        _, _, background = page.text_contrast(box)
        assert contrast("#FFFFFF", background) >= 7, f"{name_of(box)} on {background}"


def alert_lines(page):
    """The colour of the line of each type of alert. The box may be the same for all."""
    names = ("border", "border-left", "border-color")
    return {
        box["data-type"]: to_hex(colours(page.property(box, *names))[-1])
        for box in page.soup.select(".block-alert")
    }


@every_theme
@every_mode
def test_an_alert_of_danger_has_its_own_colour(slug, mode):
    lines = alert_lines(Page(slug, mode, SAMPLE))

    assert lines.pop("danger") not in lines.values()


@every_theme
@every_scheme
def test_an_alert_of_danger_has_its_own_colour_with_the_club_colours(slug, scheme):
    """A club may have for its brand the yellow of a warning."""
    mode, colours = scheme
    lines = alert_lines(Page(slug, mode, SAMPLE, club=club(slug, mode, colours)))

    assert lines.pop("danger") not in lines.values()


@every_theme
@every_mode
@pytest.mark.parametrize("style", CALL_STYLES)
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
@every_mode
@every_state
def test_the_button_of_a_call_to_action_is_seen_on_every_background(slug, mode, state):
    page = Page(slug, mode, CALLS_SAMPLE, state)

    assert faint_borders(page, ".btn") == ""
    assert unreadable(page) == ""


@every_theme
@every_scheme
@every_state
def test_the_button_of_a_call_to_action_is_seen_with_the_club_colours(slug, scheme, state):
    mode, colours = scheme
    page = Page(slug, mode, CALLS_SAMPLE, state, club=club(slug, mode, colours))

    assert faint_borders(page, ".btn") == ""
    assert unreadable(page) == ""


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


def dots_and_photo(page):
    """The two dots, and what is behind them on a white and on a black photo."""
    section = page.soup.section
    opacity = float(page.property(section.img, "opacity") or 1)
    # The dots are at the bottom, where a gradient ends.
    veil = page.fills(section.select_one(".block-hero-slider__overlay"))[-1:]
    behind = []
    for photo in ("#FFFFFF", "#000000"):
        colour = over((*parse(photo)[:3], opacity), page.backgrounds(section)[0])
        behind.append(over(veil[0], colour) if veil else colour)
    return section.select(".block-hero-slider__dot"), behind


@every_theme
@pytest.mark.parametrize(
    "scheme",
    [("light", None), ("dark", None), *SAMPLE_SCHEMES.values()],
    ids=["light", "dark", *SAMPLE_SCHEMES],
)
def test_the_dots_of_the_slider_are_visible_on_any_photo(slug, scheme):
    mode, own = scheme
    page = Page(slug, mode, SLIDER_SAMPLE, club=own and club(slug, mode, own))
    dots, photos = dots_and_photo(page)

    for dot in dots:
        # The border and the line around it. A dot without them shows with its fill.
        lines = [
            page.dimmed(dot, colour)
            for name in ("border", "box-shadow")
            for colour in colours(page.property(dot, name) or "")
        ]
        for photo in photos:
            best = max(ratio(over(line, photo), photo) for line in lines or page.fills(dot))
            assert best >= UI_MINIMUM, name_of(dot)


@every_theme
@every_mode
def test_the_focus_on_a_photo_is_visible_whatever_the_photo_is(slug, mode):
    """
    The line of the focus has a dark one on each side, whatever the photo is.

    The dark one is a shadow, which starts at the edge of the button and goes past the
    line of the focus.
    """
    sample = SLIDER_SAMPLE.replace("</main>", f"{HERO_BUTTONS}{ANIMATIONS}</main>")
    page = Page(slug, mode, sample, "focus")
    buttons = page.soup.select("a, button")

    assert len(buttons) == 18
    for button in buttons:
        [line] = colours(page.property(button, "outline-color"))
        shadow = page.property(button, "box-shadow")
        spread = float(re.fullmatch(r"0 0 0 ([\d.]+)px .+", shadow)[1])
        offset, width = (
            float(re.search(r"([\d.]+)px", page.property(button, name))[1])
            for name in ("outline-offset", "outline")
        )
        assert spread > offset + width, name_of(button)
        for photo in ("#FFFFFF", "#000000"):
            around = over(colours(shadow)[0], (*parse(photo)[:3], 1))
            assert ratio(line, around) >= UI_MINIMUM, name_of(button)


@every_theme
def test_the_pause_button_is_visible_on_any_photo(slug):
    """Its icon and its border are light, on a dark disc."""
    page = Page(slug, "light", SLIDER_SAMPLE)
    pause = page.soup.select_one(".block-hero-slider__pause")
    [border] = colours(page.property(pause, "border"))
    [icon] = colours(page.property(pause, "color"))

    for photo in ("#FFFFFF", "#000000"):
        disc = over(page.fills(pause)[0], (*parse(photo)[:3], 1))
        for light in (border, icon):
            assert ratio(light, disc) >= UI_MINIMUM


@every_theme
def test_the_animation_button_does_not_cover_the_caption(slug):
    """Some themes write the caption on the lower part of the photo."""
    page = Page(slug, "light", SLIDER_SAMPLE.replace("</main>", f"{ANIMATIONS}</main>"))
    in_a_grid, in_the_page = page.soup.select(".animation__button")

    assert page.property(in_a_grid, "bottom") == "auto"
    assert page.property(in_a_grid, "top") == page.property(in_a_grid, "left") == "0.5rem"
    caption = page.soup.select_one(".photo-grid__caption")
    if page.property(caption, "position") == "absolute":
        assert page.property(caption, "inset").startswith("auto "), "it starts from the bottom"
    assert page.property(in_the_page, "bottom") == "0.75rem"
    below = page.soup.select_one(".block-image__caption")
    assert page.property(below, "position") is None


@every_theme
@every_mode
def test_the_arrows_of_the_slider_are_visible_on_any_photo(slug, mode):
    page = Page(slug, mode, SLIDER_SAMPLE)
    arrow = page.soup.select_one(".block-hero-slider__arrow")
    _, photos = dots_and_photo(page)

    for photo in photos:
        disc = over(page.fills(arrow)[0], photo) if page.fills(arrow) else photo
        assert ratio(page.texts(arrow)[0], disc) >= UI_MINIMUM


@every_theme
def test_the_shape_says_which_dot_of_the_slider_is_the_current_one(slug):
    """The colours of the two dots may be too near on some photos."""
    page = Page(slug, "light", SLIDER_SAMPLE)
    current, other = page.soup.select(".block-hero-slider__dot")

    assert [page.property(current, side) for side in ("width", "height")] != [
        page.property(other, side) for side in ("width", "height")
    ]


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
def test_the_manifest_says_what_automatic_shows(slug):
    """The page of the themes and the colours of the app come from the manifest."""
    shown = set()
    for mode in MODES:
        page = Page(slug, mode, SAMPLE, automatic=True)
        (paper,) = page.backgrounds(page.soup.body)
        shown.add("light" if ratio(paper, BLACK) > ratio(paper, WHITE) else "dark")

    assert set(registry.installed().themes[slug].modes) == shown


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
        buttons = Page(slug, mode, MAIN_BUTTONS)
        line = buttons.property(buttons.soup.select_one("main > a"), "border", "border-color")
        if to_hex(colours(line)[0]) != values["action-edge"].upper():
            wrong.append(f"{mode} action-edge {values['action-edge']}: {line}")
    assert "\n".join(wrong) == ""


@every_theme
@every_mode
def test_an_automatic_page_has_the_colours_of_the_fixed_one(slug, mode):
    """
    So everything that is checked here holds for a site that follows the device too.

    One sample is enough: test_theme_automatic.py compares all the rules.
    """
    fixed, automatic = Page(slug, mode, SAMPLE), Page(slug, mode, SAMPLE, automatic=True)

    for one, other in zip(fixed.soup.find_all(True), automatic.soup.find_all(True)):
        assert fixed.style(one) == automatic.style(other), name_of(one)


@every_theme
def test_no_known_failure_is_left(slug):
    assert registry.installed().themes[slug].known_contrast == ()
