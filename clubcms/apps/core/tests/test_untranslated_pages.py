"""A page that does not exist in a language opens with the menu in it and its own text."""

import base64

import pytest
from bs4 import BeautifulSoup
from django.core.cache import cache
from django.utils.translation import override
from django.utils.translation import gettext as _
from wagtail.models import Locale, Page, PageViewRestriction, Site

from apps.core.languages import READING_IN
from apps.events.guests import guest_url
from apps.events.models import EventRegistration
from apps.factories import (
    ClubUserFactory,
    ContactPageFactory,
    EventPageFactory,
    EventRegistrationFactory,
    PrivacyPageFactory,
    translate,
)
from apps.website.models import (
    HomePage,
    NewsIndexPage,
    NewsletterPage,
    NewsPage,
    SiteSettings,
)

pytestmark = pytest.mark.django_db

INBOX = "messages@club.example"


@pytest.fixture(autouse=True)
def site_address():
    for language in ("it", "de"):
        Locale.objects.get_or_create(language_code=language)
    Site.objects.update(hostname="testserver", port=80)
    Site.clear_site_root_paths_cache()
    cache.clear()


@pytest.fixture
def inbox():
    settings = SiteSettings.for_site(Site.objects.get(is_default_site=True))
    settings.messages_email = INBOX
    settings.save()


@pytest.fixture
def event():
    """An event in Italian only: the site has its home page in English and in Italian."""
    page = translate(EventPageFactory(title="Spring ride", slug="spring-ride"), "it")
    page.title = "Raduno di primavera"
    page.slug = "raduno"
    page.intro = "Tre giorni sui passi."
    page.body = [("rich_text", "<p>Si parte presto.</p>")]
    page.save_revision().publish()
    Page.objects.filter(slug="spring-ride").get().delete()
    page.refresh_from_db()
    return page


def soup_of(response):
    assert response.status_code == 200
    return BeautifulSoup(response.content, "html.parser")


def menu(soup):
    return {link["data-lang"]: link["href"] for link in soup.select("a[data-lang]")}


def notice_of(soup):
    return soup.select_one("main .translation-notice")


def language_around(element):
    """The language in which a screen reader says it."""
    return next(tag["lang"] for tag in [element, *element.parents] if tag.get("lang"))


# -- The page ---------------------------------------------------------------------


def test_the_menu_opens_the_page_itself(client, event):
    soup = soup_of(client.get(event.url))

    assert event.url == "/it/raduno/"
    assert menu(soup) == {
        "de": "/de/it/raduno/", "en": "/en/it/raduno/", "it": "/it/raduno/",
    }
    assert notice_of(soup) is None


def test_the_interface_is_in_the_language_of_the_visitor_and_the_text_is_not(client, event):
    response = client.get("/de/it/raduno/")
    soup = soup_of(response)

    assert soup.html["lang"] == "de"
    assert response["Content-Language"] == "de"
    title, intro = soup.h1, soup.select_one(".page-event-detail__intro")
    body = soup.find(string="Si parte presto.").parent
    assert title.text == "Raduno di primavera"
    assert [language_around(part) for part in (title, intro, body)] == ["it", "it", "it"]
    with override("de"):
        heading = soup.find("h2", string=_("Event Details"))
    assert heading and language_around(heading) == "de"
    assert language_around(soup.select_one(".site-footer__heading")) == "de"


def test_in_its_own_language_the_page_says_nothing_about_it(client, event):
    client.get("/de/it/raduno/")

    soup = soup_of(client.get(event.url))

    assert soup.html["lang"] == "it"
    assert notice_of(soup) is None
    assert not soup.h1.has_attr("lang")
    assert soup.select_one("a[href$='register/']")["href"] == "/it/raduno/register/"


def test_the_menu_of_such_a_page_leads_to_the_same_page(client, event):
    assert menu(soup_of(client.get("/de/it/raduno/?from=home"))) == {
        "de": "/de/it/raduno/?from=home",
        "en": "/en/it/raduno/?from=home",
        "it": "/it/raduno/?from=home",
    }


def test_the_version_that_the_visitor_was_reading_is_the_one_that_opens(client, event):
    translate(event, "fr")

    assert menu(soup_of(client.get("/fr/raduno/")))["de"] == "/de/fr/raduno/"
    assert language_around(soup_of(client.get("/de/fr/raduno/")).h1) == "fr"


@pytest.mark.parametrize("place", ["", "register/?from=home"])
def test_when_the_translation_arrives_the_address_leads_to_it(client, event, place):
    german = translate(event, "de")
    german.slug = "treffen"
    german.save_revision().publish()

    response = client.get(f"/de/it/raduno/{place}")

    assert response.status_code == 302
    assert response["Location"] == f"/de/treffen/{place}"


def test_an_address_with_the_same_language_twice_leads_to_the_page(client, event):
    response = client.get("/it/it/raduno/")

    assert (response.status_code, response["Location"]) == (302, "/it/raduno/")


def test_the_home_page_too(client):
    home = HomePage(title="Club", slug="club", hero_title="Welcome riders")
    Page.objects.get(depth=1).add_child(instance=home)
    Site.objects.update(root_page=home)
    translate(home, "it")

    soup = soup_of(client.get("/de/it/"))

    assert notice_of(soup)
    assert language_around(soup.h1) == "it"
    assert menu(soup) == {"de": "/de/it/", "en": "/en/", "it": "/it/"}


def test_a_language_that_the_site_does_not_have_leads_nowhere(client, event):
    assert client.get("/de/es/raduno/").status_code == 404
    assert client.get("/de/es/").status_code == 404


def test_no_page_is_created(client, event):
    before = Page.objects.count()

    client.get("/de/it/raduno/")

    assert Page.objects.count() == before


def test_a_text_put_by_wagtail_in_another_language_has_the_notice_too(client):
    """An alias: the page is in the German tree, with the text of another language."""
    page = EventPageFactory()
    alias = page.copy_for_translation(
        Locale.objects.get(language_code="de"), copy_parents=True, alias=True
    )
    Site.clear_site_root_paths_cache()

    soup = soup_of(client.get(alias.url))

    assert alias.url.startswith("/de/")
    with override("de"):
        assert str(READING_IN["en"]) in notice_of(soup).text
    assert language_around(soup.h1) == "en"


# -- The notice -------------------------------------------------------------------


def test_the_notice_is_the_first_thing_in_the_content_and_is_read_once(client, event, inbox):
    soup = soup_of(client.get("/de/it/raduno/"))
    notice = notice_of(soup)

    with override("de"):
        assert _("This page is not available in English yet.") in notice.text
        assert str(READING_IN["it"]) in notice.text
    assert len(soup.select(".translation-notice")) == 1
    assert soup.main.find(True) is notice
    for tag in [notice, *notice.parents]:
        assert not tag.get("aria-live") and tag.get("role") not in ("alert", "status")
    assert language_around(notice) == "de"


def test_every_language_of_the_site_can_be_named(settings):
    assert set(READING_IN) == set(dict(settings.LANGUAGES))


def test_the_link_prepares_an_email_in_the_language_of_the_visitor(client, event, inbox):
    soup = soup_of(client.get("/de/it/raduno/?from=home"))
    link = notice_of(soup).a

    assert base64.b64decode(link["data-email"]).decode() == INBOX
    with override("de"):
        assert link.text.strip() == _("Ask the staff to translate this page")
        assert link["data-subject"] == _("Page to translate: %(title)s") % {"title": event.title}
        assert link["data-body"] == _(
            "Hello,\n\nI would like to read this page in English:\n\n%(title)s\n%(address)s\n"
        ) % {"title": event.title, "address": "http://testserver/it/raduno/"}


def test_the_address_is_not_in_the_page(client, event, inbox):
    response = client.get("/de/it/raduno/")

    html = response.content.decode()
    assert INBOX not in html
    assert "@club.example" not in html
    assert "mailto:" not in html
    assert "js/hidden-email" in html


def test_without_javascript_the_link_goes_to_the_contact_page(client, event, inbox):
    contact = ContactPageFactory(title="Contact us", slug="contact-us")

    link = notice_of(soup_of(client.get("/de/it/raduno/"))).a

    address, _hash, place = link["href"].partition("#")
    page = soup_of(client.get(address))
    assert address.startswith(f"{contact.url}?subject=")
    assert page.find(id=place)
    assert event.title in page.find(id="id_subject")["value"]


def test_without_an_address_the_notice_has_no_link(client, event):
    notice = notice_of(soup_of(client.get("/de/it/raduno/")))

    assert notice
    assert notice.a is None


def test_the_public_address_receives_the_requests_while_the_other_is_empty(client, event):
    settings = SiteSettings.for_site(Site.objects.get(is_default_site=True))
    settings.email = "info@club.example"
    settings.save()

    link = notice_of(soup_of(client.get("/de/it/raduno/"))).a

    assert base64.b64decode(link["data-email"]).decode() == "info@club.example"


def test_the_personal_link_of_a_guest_is_not_in_the_email(client, event, inbox):
    registration = EventRegistrationFactory(event=event, user=None, email="ada@example.org")
    address = guest_url(registration).replace("/it/", "/de/it/", 1)

    link = notice_of(soup_of(client.get(address))).a

    assert "http://testserver/it/raduno/\n" in link["data-body"]


# -- Who can read it --------------------------------------------------------------


def test_a_draft_stays_closed(client, event):
    event.unpublish()

    assert client.get("/it/raduno/").status_code == 404
    assert client.get("/de/it/raduno/").status_code == 404


def test_a_page_for_people_with_an_account_asks_them_to_sign_in(client, event, active_member):
    PageViewRestriction.objects.create(page=event, restriction_type="login")

    response = client.get("/de/it/raduno/")

    assert response.status_code == 302
    assert response["Location"].endswith("?next=/de/it/raduno/")
    client.force_login(active_member)
    assert soup_of(client.get("/de/it/raduno/")).h1.text == event.title


def test_a_page_with_a_password_asks_for_it(client, event):
    PageViewRestriction.objects.create(
        page=event, restriction_type="password", password="secret"
    )

    response = client.get("/de/it/raduno/")

    assert "Si parte presto" not in response.content.decode()
    assert BeautifulSoup(response.content, "html.parser").select("input[type=password]")


def test_a_page_for_a_group_stays_closed_to_the_others(client, event, active_member, django_user_model):
    from django.contrib.auth.models import Group

    group = Group.objects.create(name="Board")
    restriction = PageViewRestriction.objects.create(page=event, restriction_type="groups")
    restriction.groups.add(group)
    client.force_login(active_member)

    original, other = client.get("/it/raduno/"), client.get("/de/it/raduno/")

    assert original.status_code == other.status_code != 200


def test_a_section_that_is_off_stays_closed(client, event, switch):
    page = NewsletterPage(title="Lettere", slug="lettere", locale=event.locale)
    event.get_parent().add_child(instance=page)
    switch(newsletter_enabled=False)
    assert client.get("/it/lettere/").status_code == 404
    assert client.get("/de/it/lettere/").status_code == 404

    switch(newsletter_enabled=True)

    assert client.get("/de/it/lettere/").status_code == 200


# -- Forms and addresses below the page -------------------------------------------


def test_a_registration_stays_in_the_language_of_the_visitor(client, event, mailoutbox):
    soup = soup_of(client.get("/de/it/raduno/"))
    address = soup.select_one("a[href$='register/']")["href"]
    assert address == "/de/it/raduno/register/"
    form = soup_of(client.get(address))
    assert form.html["lang"] == "de"

    response = client.post(
        address,
        {
            "first_name": "Ada", "last_name": "Rossi", "email": "ada@example.org",
            "guests": 0, "form_ts": 1,
        },
    )

    registration = EventRegistration.objects.get()
    assert registration.event_id == event.pk
    assert response.status_code == 302
    assert response["Location"].startswith("/de/it/raduno/registration/")
    assert soup_of(client.get(response["Location"])).html["lang"] == "de"


def test_who_must_sign_in_comes_back_to_the_form(client, event):
    event.allow_guests = False
    event.save_revision().publish()

    response = client.get("/de/it/raduno/register/")

    assert response["Location"].endswith("?next=/de/it/raduno/register/")


def test_the_calendar_file(client, event):
    response = client.get("/de/it/raduno/ics/")

    assert response["Content-Type"] == "text/calendar"
    assert "Raduno di primavera" in response.content.decode()
    assert response["X-Robots-Tag"] == "noindex"


def test_a_refused_form_keeps_the_menu(event):
    from django.test import Client

    response = Client(enforce_csrf_checks=True).post("/de/it/raduno/register/")

    assert response.status_code == 403
    soup = BeautifulSoup(response.content, "html.parser")
    assert menu(soup) == {
        "de": "/de/it/raduno/", "en": "/en/it/raduno/", "it": "/it/raduno/",
    }
    assert notice_of(soup) is None


def test_an_address_that_leads_nowhere(client, event):
    response = client.get("/de/it/nothing-here/")

    assert response.status_code == 404
    soup = BeautifulSoup(response.content, "html.parser")
    assert menu(soup) == {"de": "/de/", "en": "/en/", "it": "/it/"}
    assert notice_of(soup) is None


def test_the_links_of_the_forms_are_in_the_language_of_the_visitor(client, event, inbox):
    contact = translate(ContactPageFactory(slug="contact-us"), "it")
    Page.objects.filter(slug="contact-us", locale__language_code="en").get().delete()
    german = translate(PrivacyPageFactory(slug="privacy"), "de")

    soup = soup_of(client.get(contact.url.replace("/it/", "/de/it/", 1)))

    assert soup.select_one(f".page-contact__form a[href='{german.url}']")


def test_the_message_of_the_contact_form_leaves(client, event, inbox, mailoutbox):
    import time

    contact = translate(ContactPageFactory(slug="contact-us"), "it")
    address = contact.url.replace("/it/", "/de/it/", 1)

    response = client.post(
        address,
        {
            "name": "Ada", "email": "ada@example.org", "subject": "Hallo", "message": "Hallo!",
            "website": "", "form_ts": str(int(time.time()) - 60),
        },
    )

    assert (response.status_code, response["Location"]) == (302, f"{address}?sent=1")
    assert [mail.to for mail in mailoutbox] == [[INBOX]]


def test_the_titles_of_a_list_have_their_language(client, event):
    index = NewsIndexPage(title="Notizie", slug="notizie", locale=event.locale)
    event.get_parent().add_child(instance=index)
    index.add_child(instance=NewsPage(title="Si riparte", slug="si-riparte", locale=event.locale))

    soup = soup_of(client.get("/de/it/notizie/"))

    assert language_around(soup.find("a", string=lambda text: text and "Si riparte" in text)) == "it"


# -- Search engines and caches ----------------------------------------------------


@pytest.mark.parametrize("place", ["", "register/"])
def test_search_engines_are_sent_to_the_original(client, event, place):
    response = client.get(f"/de/it/raduno/{place}?from=home")
    soup = soup_of(response)

    assert response["X-Robots-Tag"] == "noindex"
    original = f"http://testserver/it/raduno/{place}"
    assert soup.head.select_one("link[rel=canonical]")["href"] == original
    assert soup.head.select_one("meta[property='og:url']")["content"] == original
    assert "/de/it/" not in "".join(map(str, soup.head.select("script[type='application/ld+json']")))
    links = soup.head.select("link[rel=alternate][hreflang]")
    assert {link["href"] for link in links} == {original}


def test_a_form_drawn_without_its_page_names_the_original_too(client, event, switch):
    switch(newsletter_enabled=True)
    page = NewsletterPage(title="Lettere", slug="lettere", locale=event.locale)
    event.get_parent().add_child(instance=page)

    head = soup_of(client.get("/de/it/lettere/subscribe/")).head

    original = "http://testserver/it/lettere/subscribe/"
    assert head.select_one("link[rel=canonical]")["href"] == original


def test_the_original_can_still_be_found(client, event):
    response = client.get("/it/raduno/")

    assert "X-Robots-Tag" not in response
    assert "noindex" not in str(soup_of(response).head)


def test_the_sitemap_has_only_the_original(client, event):
    client.get("/de/it/raduno/")

    sitemap = client.get("/sitemap.xml").content.decode()

    assert "http://testserver/it/raduno/" in sitemap
    assert "/de/it/" not in sitemap


def test_one_language_is_never_served_for_another(client, event):
    """The language is in the address, and nothing keeps the page between two requests."""
    client.cookies["django_language"] = "fr"
    found = {}
    for address in ("/de/it/raduno/", "/it/raduno/", "/en/it/raduno/", "/de/it/raduno/"):
        response = client.get(address, headers={"accept-language": "es"})
        soup = soup_of(response)
        found[address] = (soup.html["lang"], response["Content-Language"])
        assert soup.select_one("a[href$='register/']")["href"] == f"{address}register/"

    assert found == {
        "/de/it/raduno/": ("de", "de"),
        "/it/raduno/": ("it", "it"),
        "/en/it/raduno/": ("en", "en"),
    }


def test_a_member_reads_it_too(client, event):
    client.force_login(ClubUserFactory())

    assert notice_of(soup_of(client.get("/de/it/raduno/")))
