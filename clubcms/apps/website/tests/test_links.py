"""The links written by hand: what the admin accepts, and where the site leads."""

import re

import pytest
from django.core.exceptions import ValidationError
from django.template import Context, Template
from django.template.loader import render_to_string
from django.utils.translation import override
from wagtail.models import Locale, Page, Site

from apps.factories import FooterFactory, NavbarFactory
from apps.website.blocks import content, hero
from apps.website.blocks.email import NewsletterButtonBlock
from apps.website.links import LinkBlock, LinkField, validate_link
from apps.website.models import (
    AboutPage,
    ContactPage,
    FooterMenuItem,
    FooterSocialLink,
    HomePage,
    NavbarItem,
    SiteSettings,
)
from apps.website.models.pages import EventDetailPage

FIELDS = [
    (HomePage, "primary_cta_url"),
    (HomePage, "secondary_cta_url"),
    (ContactPage, "membership_cta_url"),
    (NavbarItem, "link_url"),
    (FooterMenuItem, "link_url"),
]
BLOCKS = [
    (content.CardBlock, "link_url"),
    (content.CTABlock, "button_url"),
    (content.PricingPlanBlock, "cta_url"),
    (hero.HeroSlideBlock, "cta_url"),
    (hero.HeroBannerBlock, "cta_url"),
    (hero.HeroBannerBlock, "secondary_cta_url"),
    (hero.HeroVideoBlock, "cta_url"),
    (hero.HeroVideoBlock, "video_url"),
    (NewsletterButtonBlock, "url"),
]
GOOD = [
    "https://example.com",
    "http://example.com:8080/path/?q=1&b=due#top",
    "HTTPS://Example.com/",
    "https://it.wikipedia.org/wiki/Città",
    "http://localhost:8888/",
    "/",
    "/events/",
    "/it/diventa-socio",
    "/events/?page=2&type=rally#list",
    "/documents/12/statute.pdf",
    "/città/",
    "#contacts",
]
BAD = {
    "another site without the scheme": "//evil.example",
    "a backslash that browsers read as a slash": "/\\evil.example",
    "only backslashes": "\\\\evil.example",
    "a backslash later": "/events\\list",
    "a backslash in the domain": "https://example.com\\@evil.example/",
    "a tab that browsers drop": "/\t/evil.example",
    "a new line that browsers drop": "/\n/evil.example",
    "a null character": "/events/\x00",
    "another control character": "/\x1fevents/",
    "a space": "/our events/",
    "a space that looks like none": "/our\u00a0events/",
    "a space in an outside address": "https://example.com/our events/",
    "a script": "javascript:alert(1)",
    "a script in capitals": "JavaScript:alert(1)",
    "a script split by a tab": "java\tscript:alert(1)",
    "a script that looks like an address": "javascript://example.com/%0aalert(1)",
    "a page in the address": "data:text/html,<script>alert(1)</script>",
    "an old script": "vbscript:msgbox(1)",
    "a file": "file:///etc/passwd",
    "another scheme": "ftp://example.com/",
    "an email address": "mailto:info@example.com",
    "no first slash": "events/",
    "no first slash, one word": "events",
    "a domain without the scheme": "www.example.com",
    "the folder above": "../events/",
    "this folder": "./events/",
    "only a query": "?page=2",
    "an anchor without a name": "#",
    "a scheme with one slash": "https:/example.com",
    "a scheme without a domain": "https:///events/",
}
WHAT_TO_WRITE = ["https://", "/events/", "#"]


# ── What the admin accepts ─────────────────────────────────────────────────


@pytest.mark.parametrize("address", GOOD)
def test_a_good_address(address):
    validate_link(address)
    assert LinkBlock().clean(address) == address
    assert NavbarItem._meta.get_field("link_url").formfield().clean(address) == address


@pytest.mark.parametrize("address", BAD.values(), ids=BAD)
def test_a_bad_address_is_refused_and_the_message_says_what_to_write(address):
    field = NavbarItem._meta.get_field("link_url")
    for check in (validate_link, field.formfield().clean, LinkBlock().clean):
        with override("en"), pytest.raises(ValidationError) as refused:
            check(address)
        text = " ".join(refused.value.messages)
        if "Null characters" not in text:  # Django refuses these before
            assert all(example in text for example in WHAT_TO_WRITE), text
    # Also what does not come from a form
    with pytest.raises(ValidationError):
        NavbarItem(label="Menu", link_url=address).clean_fields(exclude=["navbar"])


def test_spaces_around_a_pasted_address_do_not_count():
    assert LinkBlock().clean("  /events/\n") == "/events/"


@pytest.mark.parametrize("model, name", FIELDS, ids=lambda value: getattr(value, "__name__", value))
def test_the_fields_beside_a_page(model, name):
    field = model._meta.get_field(name)

    assert isinstance(field, LinkField)
    assert field.max_length == 200  # the column of before
    # With type="url" the browser itself would refuse /events/
    assert field.formfield().widget.input_type == "text"
    with override("en"):
        assert "starts with /" in str(field.help_text)


@pytest.mark.parametrize("block, name", BLOCKS, ids=lambda value: getattr(value, "__name__", value))
def test_the_blocks_beside_a_page(block, name):
    child = block().child_blocks[name]

    assert isinstance(child, LinkBlock)
    assert child.clean("/events/") == "/events/"
    if not child.required:
        assert child.clean("") == ""
    assert child.field.widget.input_type == "text"
    with override("en"):
        assert "starts with /" in str(child.field.help_text)


def test_outside_addresses_stay_as_they_were():
    fields = [
        FooterSocialLink._meta.get_field("url"),
        SiteSettings._meta.get_field("facebook_url"),
        SiteSettings._meta.get_field("canonical_domain"),
        EventDetailPage._meta.get_field("organizer_url"),
    ]
    blocks = [
        content.PartnerBlock().child_blocks["url"],
    ]
    for check in [field.formfield().clean for field in fields] + [block.clean for block in blocks]:
        check("https://example.com/")
        with pytest.raises(ValidationError):
            check("/events/")


def test_the_button_of_an_email_needs_a_page():
    address = NewsletterButtonBlock().child_blocks["url"]

    assert address.clean("/events/#list") == "/events/#list"
    with override("en"), pytest.raises(ValidationError) as refused:
        address.clean("#contacts")
    assert "/events/" in refused.value.messages[0]


# ── Where the link leads ───────────────────────────────────────────────────


@pytest.fixture()
def site(db):
    """A club at club.example, with the page "members" in English and "soci" in Italian."""
    english = Locale.objects.get_or_create(language_code="en")[0]
    italian = Locale.objects.get_or_create(language_code="it")[0]
    root = Page.get_first_root_node()
    home = root.add_child(instance=HomePage(title="Club", slug="club", locale=english))
    site = Site.objects.get(is_default_site=True)
    site.hostname, site.port, site.root_page = "club.example", 443, home
    site.save()
    casa = home.copy_for_translation(italian)
    casa.save_revision().publish()
    home.add_child(instance=AboutPage(title="Members", slug="members", locale=english))
    casa.add_child(instance=AboutPage(title="Soci", slug="soci", locale=italian))
    casa.add_child(instance=AboutPage(title="Bozza", slug="bozza", locale=italian, live=False))
    return site


def link(rf, address, host="club.example", language="it"):
    request = rf.get("/", headers={"host": host})
    template = Template("{% load website_tags %}<a {% link_attrs address %}>")
    with override(language):
        return template.render(Context({"address": address, "request": request}))


NEW_TAB = ' target="_blank" rel="noopener noreferrer"'


@pytest.mark.parametrize(
    "address",
    [
        "https://example.com/",
        "https://club.example.evil.example/",
        "https://club.example@evil.example/",
        "https://evil.example/club.example/",
        "https://shop.club.example/",
        "https://club.example:8443/",  # another program on the same server
    ],
)
def test_another_site_opens_in_a_new_tab(rf, site, address):
    assert link(rf, address) == f'<a href="{address}"{NEW_TAB}>'


@pytest.mark.parametrize(
    "address, path",
    [
        ("/it/soci/?a=1&b=2#x", "/it/soci/?a=1&amp;b=2#x"),
        ("#contacts", "#contacts"),
        ("https://club.example/it/soci/#x", "/it/soci/#x"),
        ("https://CLUB.example:443/it/soci/", "/it/soci/"),
        ("http://www.club.example/it/soci/?a=1", "/it/soci/?a=1"),
        ("https://club.example", "/it/"),
        # Without the domain this one would lead to evil.example
        ("https://club.example//evil.example/", "https://club.example//evil.example/"),
    ],
)
def test_the_same_site_opens_in_the_same_tab(rf, site, address, path):
    assert link(rf, address) == f'<a href="{path}">'
    assert link(rf, address, host="www.club.example") == f'<a href="{path}">'


@pytest.mark.parametrize(
    "address, language, path",
    [
        ("/soci/", "it", "/it/soci/"),
        ("/soci?a=1#x", "it", "/it/soci/?a=1#x"),
        ("https://club.example/soci/", "it", "/it/soci/"),
        ("/members/", "en", "/en/members/"),
        ("/", "it", "/it/"),
        # No page there in this language: the site chooses, as it does without a link
        ("/soci/", "en", "/soci/"),
        ("/bozza/", "it", "/bozza/"),
        ("/documents/12/statute.pdf", "it", "/documents/12/statute.pdf"),
        ("/en/members/", "it", "/en/members/"),
    ],
)
def test_an_address_without_language_stays_in_the_one_of_the_page(
    rf, site, address, language, path
):
    assert link(rf, address, language=language) == f'<a href="{path}">'


def test_an_address_cannot_add_attributes(rf, site):
    """Whatever the database holds."""
    assert link(rf, '/" onclick="alert(1)') == '<a href="/&quot; onclick=&quot;alert(1)">'


def test_without_a_request_only_the_domain_counts(site):
    template = Template("{% load website_tags %}<a {% link_attrs address %}>")

    with override("it"):
        assert template.render(Context({"address": "/it/soci/"})) == '<a href="/it/soci/">'
        assert NEW_TAB in template.render(Context({"address": "https://club.example/"}))


# ── In the pages ───────────────────────────────────────────────────────────

VALUES = {
    "cta_block": (content.CTABlock, {"title": "T", "button_text": "Go", "button_url": ""}),
    "card_block": (content.CardBlock, {"title": "T", "link_text": "Go", "link_url": ""}),
    "cards_grid_block": (
        content.CardsGridBlock,
        {"cards": [{"title": "T", "link_text": "Go", "link_url": ""}]},
    ),
    "pricing_table_block": (
        content.PricingTableBlock,
        {"plans": [{"name": "T", "price": "1", "cta_text": "Go", "cta_url": ""}]},
    ),
    "hero_slider_block": (
        hero.HeroSliderBlock,
        {"slides": [{"title": "T", "cta_text": "Go", "cta_url": ""}]},
    ),
    "hero_banner_block": (
        hero.HeroBannerBlock,
        {"cta_text": "Go", "cta_url": "", "secondary_cta_text": "Go", "secondary_cta_url": ""},
    ),
    "hero_video_block": (hero.HeroVideoBlock, {"title": "T", "cta_text": "Go", "cta_url": ""}),
}


def filled(value, address):
    if isinstance(value, list):
        return [filled(item, address) for item in value]
    if isinstance(value, dict):
        return {
            key: address if key.endswith("_url") else filled(item, address)
            for key, item in value.items()
        }
    return value


@pytest.mark.parametrize("name", VALUES)
def test_every_block_opens_its_links_the_same_way(rf, site, name):
    block, value = VALUES[name]
    block = block()

    def links(address):
        html = block.render(
            block.to_python(filled(value, address)),
            context={"request": rf.get("/", headers={"host": "club.example"})},
        )
        return [tag for tag in re.findall(r"<a\s[^>]*>", html) if "href" in tag]

    with override("it"):
        inside, outside = links("https://club.example/soci/"), links("https://example.com/")

    assert inside and len(inside) == len(outside)
    assert all('href="/it/soci/"' in tag and "target=" not in tag for tag in inside)
    assert all('href="https://example.com/"' in tag and NEW_TAB in tag for tag in outside)


def test_the_buttons_of_the_home_and_of_the_contacts(client, site):
    for home in HomePage.objects.all():
        home.primary_cta_text = home.secondary_cta_text = "Go"
        home.primary_cta_url, home.secondary_cta_url = "/soci/", "https://example.com/"
        home.body = [
            ("rich_text", "<p>Hello</p>"),
            ("cta", {"title": "T", "button_text": "Go", "button_url": "/soci/"}),
        ]
        home.save()
    casa = HomePage.objects.get(locale__language_code="it")
    casa.add_child(
        instance=ContactPage(
            title="Contatti",
            slug="contatti",
            locale=casa.locale,
            membership_title="Soci",
            membership_cta_url="/soci/",
        )
    )

    page = client.get("/it/", headers={"host": "club.example"}).content.decode()
    contacts = client.get("/it/contatti/", headers={"host": "club.example"}).content.decode()

    to_the_members = re.findall(r'<a href="/it/soci/"[^>]*>', page)
    assert len(to_the_members) == 2
    assert not any("target=" in tag for tag in to_the_members)
    assert f'<a href="https://example.com/"{NEW_TAB}' in page
    assert re.search(r'<a href="/it/soci/" class="btn btn-primary page-contact__cta-btn">', contacts)


def test_the_menu_and_the_footer(rf, site):
    navbar, footer = NavbarFactory(), FooterFactory()
    for number, address in enumerate(["/soci/", "https://club.example/soci/", "https://example.com/"]):
        NavbarItem.objects.create(
            navbar=navbar, label="Go", link_url=address, sort_order=number, open_new_tab=number == 2
        )
        FooterMenuItem.objects.create(footer=footer, label="Go", link_url=address, sort_order=number)
    settings = SiteSettings.for_site(site)
    settings.navbar, settings.footer = navbar, footer
    settings.save()
    request = rf.get("/it/", headers={"host": "club.example"})

    for template in ("includes/navbar.html", "includes/footer.html"):
        with override("it"):
            html = render_to_string(template, request=request)
        inside = re.findall(r'<a href="/it/soci/"[^>]*>', html)
        assert len(inside) == 2, template
        assert not any("target=" in tag for tag in inside)
        [outside] = re.findall(r'<a href="https://example.com/"[^>]*>', html)
        assert 'target="_blank" rel="noopener noreferrer"' in outside
