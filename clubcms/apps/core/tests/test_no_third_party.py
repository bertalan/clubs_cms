"""Opening a page contacts no other site.

Another site would learn the address of every visitor, and what they read. Scripts,
styles, fonts and images come from here; a map, a video or an image of someone else
waits for a click, inside <template> (static/js/on-click.js).
"""

import re
from datetime import date, timedelta
from html.parser import HTMLParser
from urllib.parse import urlsplit

import pytest
from django.conf import settings as django_settings
from django.urls import NoReverseMatch
from django.utils import timezone
from wagtail import hooks
from wagtail.contrib.routable_page.models import RoutablePageMixin
from wagtail.embeds.embeds import get_embed_hash
from wagtail.embeds.models import Embed
from wagtail.models import Page, Site, get_page_models

from apps.core.theming import registry
from apps.events.models import EventRegistration
from apps.factories import (
    ClubUserFactory,
    ContactPageFactory,
    ExternalEventFactory,
    FederatedClubFactory,
)
from apps.website.models import SiteSettings

BASE_DIR = django_settings.BASE_DIR
THEMES = list(registry.installed().themes)
# The services a club can turn on, off by default. Nothing else is accepted.
CAPTCHA_HOSTS = {"turnstile": "challenges.cloudflare.com", "hcaptcha": "js.hcaptcha.com"}

# ── What a page loads ────────────────────────────────────────────────────

CSS_ADDRESS = re.compile(r"""@import\s+["']([^"']+)|url\(\s*["']?([^"')]+)""", re.I)
FULL_ADDRESS = re.compile(r"""(?:https?:)?//[a-z0-9{][\w.{}-]*\.[a-z]{2,}""", re.I)
# The <link> that a browser follows by itself. "canonical" and "alternate" are not here.
LOADING_LINKS = {
    "apple-touch-icon", "dns-prefetch", "icon", "manifest", "mask-icon",
    "modulepreload", "preconnect", "prefetch", "preload", "stylesheet",
}
SOURCES = {
    "audio": ["src"], "embed": ["src"], "iframe": ["src"], "image": ["href", "xlink:href"],
    "img": ["src"], "input": ["src"], "object": ["data"], "script": ["src"],
    "source": ["src"], "track": ["src"], "use": ["href", "xlink:href"],
    "video": ["src", "poster"],
}


def css_addresses(css):
    css = re.sub(r"/\*.*?\*/", "", css, flags=re.S)
    return [first or second for first, second in CSS_ADDRESS.findall(css)]


class Loads(HTMLParser):
    """The addresses that a browser asks for while it opens a page."""

    def __init__(self, html):
        super().__init__()
        self.found = []
        self._templates = 0
        self._inside = None
        self.feed(html)

    def handle_starttag(self, tag, attrs):
        attrs = {name: value or "" for name, value in attrs}
        self._templates += tag == "template"
        if self._templates:
            return
        self.found += [attrs[name] for name in SOURCES.get(tag, []) if name in attrs]
        if tag == "link" and LOADING_LINKS & set(attrs.get("rel", "").lower().split()):
            self.found.append(attrs.get("href", ""))
        for name in ("srcset", "imagesrcset"):
            self.found += [part.split()[0] for part in attrs.get(name, "").split(",") if part.strip()]
        self.found += css_addresses(attrs.get("style", ""))
        # Data for a script or for search engines loads nothing.
        if tag == "style" or (tag == "script" and "json" not in attrs.get("type", "")):
            self._inside = tag

    def handle_endtag(self, tag):
        self._templates -= tag == "template"
        self._inside = None

    def handle_data(self, data):
        if self._inside == "style":
            self.found += css_addresses(data)
        elif self._inside == "script":
            self.found += FULL_ADDRESS.findall(data)


def outside(addresses):
    hosts = {urlsplit(address.strip()).netloc for address in addresses}
    return sorted(hosts - {"", "testserver"})


def test_the_check_sees_what_a_page_loads():
    html = """
        <link rel="stylesheet" href="https://a.example/a.css">
        <link rel="preconnect" href="//b.example">
        <link rel="canonical" href="https://no.example/">
        <style>@import 'https://c.example/c.css'; p { background: url(//d.example/d.png) }</style>
        <p style="background: url('https://e.example/e.png')">
        <a href="https://no.example/">link</a> <img src="/media/x.png" srcset="//f.example/f.png 2x">
        <video poster="https://g.example/g.png"><source src="https://h.example/h.mp4"></video>
        <iframe src="https://i.example/"></iframe>
        <script>load('https://{s}.j.example/' + z)</script>
        <script type="application/ld+json">{"url": "https://no.example"}</script>
        <template><iframe src="https://no.example"></iframe></template>
        <img src="http://testserver/media/y.png">
    """

    assert outside(Loads(html).found) == [
        *(f"{letter}.example" for letter in "abcdefghi"), "{s}.j.example",
    ]


# ── A site with everything that could call another one ───────────────────

VIDEO = "https://www.youtube.com/watch?v=abc123"
BLOCKS = [
    ("rich_text", f'<p>Text</p><embed embedtype="media" url="{VIDEO}"/>'),
    ("video_embed", {"video": VIDEO, "caption": "Ride"}),
    ("map", {"coordinates": "45.5,9.25", "address": "Lecco"}),
    ("social_feed", {"platform": "instagram", "embed_url": "https://www.instagram.com/club/"}),
]


def values_for(model):
    """Values for the fields of a page type, so that all of its template shows."""
    names = {field.name for field in model._meta.get_fields()}
    values = {
        "start_date": timezone.now() + timedelta(days=30),
        "publication_date": timezone.now(),
        "latitude": "45.5",
        "longitude": "9.25",
        "location_name": "Square",
        "location_coordinates": "45.5,9.25",
        "display_date": date.today(),
        "website": "https://partner.example/",
        "youtube_url": VIDEO,
        "contribution_type": "story",
    }
    if model.__name__ == "SaleConditionsPage":
        values["body"] = "<p>Who cancels in time gets the money back.</p>"
    return {name: value for name, value in values.items() if name in names}


def fill_body(page):
    """Add the blocks that this page type accepts to its body."""
    field = getattr(page, "body", None)
    children = getattr(getattr(field, "stream_block", None), "child_blocks", {})
    for name, value in BLOCKS:
        if name in children:
            field.append((name, children[name].to_python(value)))


@pytest.fixture()
def pages(all_functions_on, active_member):
    """One page for each type, below the home page."""
    Embed.objects.create(
        url=VIDEO,
        hash=get_embed_hash(VIDEO),
        type="video",
        provider_name="YouTube",
        html='<iframe src="https://www.youtube.com/embed/abc123"></iframe>',
        width=200,
        height=113,
    )
    site = Site.objects.get(is_default_site=True)
    site_settings = SiteSettings.for_site(site)
    site_settings.map_default_center = "45.5,9.25"
    site_settings.pwa_name = "Club"
    site_settings.email = "club@example.org"
    for name in ("facebook_url", "youtube_url", "github_url"):
        setattr(site_settings, name, "https://social.example/club")
    site_settings.save()
    club = FederatedClubFactory(logo_url="https://partner.example/logo.png")
    ExternalEventFactory(
        source_club=club, is_approved=True, image_url="https://partner.example/ride.jpg"
    )
    found = {}
    for number, model in enumerate(sorted(get_page_models(), key=lambda m: m.__name__)):
        if model is Page:
            continue
        page = model(title=model.__name__, slug=f"p{number}", **values_for(model))
        fill_body(page)
        found[model.__name__] = site.root_page.add_child(instance=page)
    EventRegistration.objects.create(event=found["EventDetailPage"], user=active_member)
    return found


def addresses_of(page):
    """The page and its parts that need no argument."""
    yield page.url
    if isinstance(page, RoutablePageMixin):
        for pattern in page.get_subpage_urls():
            try:
                yield page.url + page.reverse_subpage(pattern.name)
            except NoReverseMatch:
                pass


def read(client, address):
    """The HTML of an address, or None: a file, a redirect, a page for others."""
    response = client.get(address)
    assert response.status_code < 500, address
    if response.status_code != 200:
        return None
    if not response["Content-Type"].startswith("text/html"):
        return None
    return response.content.decode()


def calls(client, addresses):
    """The other sites that each address contacts, and how many pages were read."""
    pages = {address: read(client, address) for address in addresses}
    read_pages = {address: html for address, html in pages.items() if html}
    found = {address: outside(Loads(html).found) for address, html in read_pages.items()}
    return {address: hosts for address, hosts in found.items() if hosts}, len(read_pages)


OTHER_PAGES = [
    "/en/account/login/", "/en/account/signup/", "/en/account/password/reset/",
    "/offline/", "/en/events/", "/en/notifications/",
]
MAIN_PAGES = [
    "HomePage", "AboutPage", "NewsPage", "EventsPage", "EventDetailPage", "ContactPage",
    "GalleryPage", "PartnerPage", "PlacePage", "PlaceIndexPage", "FederationInfoPage",
    "MutualAidPage",
]
MEMBER_PAGES = ["profile", "card", "aid", "directory"]


@pytest.mark.parametrize("theme", THEMES)
def test_the_main_pages_in_every_theme(client, active_member, pages, theme):
    SiteSettings.objects.update(theme=theme)
    addresses = [pages[name].url for name in MAIN_PAGES]
    addresses += [f"{pages['MembersAreaPage'].url}{part}/" for part in MEMBER_PAGES]
    client.force_login(active_member)

    problems, number = calls(client, addresses)

    assert problems == {}
    assert number == len(addresses)
    html = client.get(addresses[0]).content.decode()
    assert f"/css/themes/{theme}/" in html


@pytest.mark.parametrize("who", ["visitor", "member"])
def test_every_kind_of_page(client, active_member, pages, who):
    if who == "member":
        client.force_login(active_member)
    addresses = [address for page in pages.values() for address in addresses_of(page)]

    problems, number = calls(client, addresses + OTHER_PAGES)

    assert problems == {}
    assert number > len(pages)


@pytest.mark.parametrize("provider, host", CAPTCHA_HOSTS.items())
def test_the_captcha_is_the_only_exception_and_the_club_turns_it_on(
    client, pages, provider, host
):
    SiteSettings.objects.update(
        captcha_provider=provider, captcha_site_key="key", captcha_secret_key="secret"
    )
    form, news = pages["ContactPage"].url, pages["NewsPage"].url

    assert calls(client, [form, news])[0] == {form: [host]}


# ── The files of the project ─────────────────────────────────────────────

# The map after its button, and a link. The address search asks this site: see
# apps/core/addresses.py.
SCRIPT_HOSTS = {"tile.openstreetmap.org", "www.openstreetmap.org"}


def project_files(pattern):
    """Path and text of our files. The libraries in static/vendor are apart."""
    for folder in ("static", "themes", "templates", "apps"):
        for path in sorted((BASE_DIR / folder).rglob(pattern)):
            yield str(path.relative_to(BASE_DIR)), path.read_text(encoding="utf-8")


def test_no_stylesheet_names_another_site():
    files = {name: outside(css_addresses(css)) for name, css in project_files("*.css")}

    assert "static/vendor/leaflet/leaflet.css" in files
    assert {name: hosts for name, hosts in files.items() if hosts} == {}


def test_the_scripts_name_only_services_that_wait_for_somebody():
    found = {
        host
        for name, script in project_files("*.js")
        if not name.startswith("static/vendor/")
        for host in outside(FULL_ADDRESS.findall(script))
    }

    assert found == SCRIPT_HOSTS


def test_no_template_names_a_file_of_another_site():
    files = {name: outside(Loads(html).found) for name, html in project_files("*.html")}

    assert "templates/notifications/emails/base.html" in files
    assert {name: hosts for name, hosts in files.items() if hosts} == {}


def test_no_field_of_the_settings_puts_its_own_code_in_the_pages():
    """A snippet pasted in the admin could load anything, for every visitor."""
    raw = re.compile(r"\{\{[^}]*SiteSettings\.[^}]*\|\s*safe\b")
    found = {name for name, html in project_files("*.html") if raw.search(html)}

    assert found == set()


def test_the_admin_gives_no_member_to_an_avatar_service(client, db):
    """Wagtail asks Gravatar for a picture with a hash of the email of each member."""
    client.force_login(ClubUserFactory(is_staff=True, is_superuser=True))
    addresses = ["/admin/", "/admin/users/", "/admin/account/"]

    assert calls(client, addresses) == ({}, len(addresses))


def test_what_the_project_adds_to_the_admin(db):
    added = [
        add
        for name in ("insert_global_admin_css", "insert_global_admin_js", "insert_editor_js")
        for add in hooks.get_hooks(name)
        if add.__module__.startswith("apps.")
    ]

    assert {add.__name__: outside(Loads(add()).found) for add in added} == {
        add.__name__: [] for add in added
    }
    assert len(added) >= 4
