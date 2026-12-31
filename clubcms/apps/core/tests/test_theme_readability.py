"""Colours that are hard to read: the admin says it and never stops anybody."""

import re
from dataclasses import replace

import pytest
from django.test import Client
from django.urls import reverse
from django.utils.translation import override
from wagtail.models import Site

from apps.core.theming import readability, tokens
from apps.core.theming.colour import contrast
from apps.core.theming.contract import SAMPLE_SCHEMES
from apps.core.theming.models import Theme
from apps.core.theming.resolver import for_settings
from apps.factories import ClubUserFactory, ColorSchemeFactory
from apps.website.models import ColorScheme, SiteSettings

# The accent is also the current page in the menu, on the main colour.
GOOD = SAMPLE_SCHEMES["racing red"][1] | {"accent": "#FFE08A"}
WARNING = "hard to read"


@pytest.fixture()
def admin(db):
    browser = Client()
    browser.force_login(ClubUserFactory(is_superuser=True))
    return browser


@pytest.fixture()
def site_settings(db):
    settings = SiteSettings.for_site(Site.objects.get(is_default_site=True))
    settings.theme = "zen"
    settings.color_scheme = None
    settings.save()
    return settings


def with_colours(site_settings, **colours):
    site_settings.color_scheme = ColorSchemeFactory(name="Ours", **(GOOD | colours))
    site_settings.save()
    return for_settings(site_settings)


def names(spots):
    return [str(spot.name) for spot in spots]


def page_of(admin):
    return admin.get(reverse("themes_admin")).content.decode()


# -- What is hard to read -------------------------------------------------------


def test_every_text_has_a_name_for_people():
    assert set(readability.NAMES) == {*tokens.TEXT_ON, *tokens.UI_ON}


def test_the_weak_texts_of_a_theme_are_those_known_to_its_manifest(db):
    for theme in Theme.objects.all():
        known = {
            pair.split(": ")[1].split(" on ")[0]
            for pair in theme.definition.known_contrast
        }
        expected = {str(readability.NAMES[name]) for name in known}
        assert set(names(readability.of_theme(theme.definition))) == expected, theme.slug


def test_a_text_counts_once_with_its_lowest_contrast(db):
    velocity = Theme.objects.get(slug="velocity").definition
    light = velocity.tokens["light"] | {"link-hover": "#999999"}
    weak = replace(velocity, modes=("light",), tokens={"light": light})

    (spot,) = readability.of_theme(weak)

    ratios = [
        contrast("#999999", weak.values("light")[background])
        for background in tokens.TEXT_ON["link-hover"]
    ]
    assert len(ratios) > 1
    assert spot.name == "Links under the pointer"
    assert float(spot.ratio) == pytest.approx(min(ratios), abs=0.01)


def test_without_colours_of_the_club_there_is_nothing_to_say(site_settings):
    assert readability.of_club(for_settings(site_settings)) == []


def test_good_colours_give_no_warning(site_settings):
    assert readability.of_club(with_colours(site_settings)) == []


@pytest.mark.parametrize(
    "colours, name",
    [
        ({"text_primary": "#999999"}, "Text"),
        ({"text_muted": "#BBBBBB"}, "Secondary text"),
        ({"surface": "#111111"}, "Text"),
    ],
)
def test_the_colours_are_judged_as_the_pages_show_them(site_settings, colours, name):
    """The pages use the two texts of the club as they are."""
    assert name in names(readability.of_club(with_colours(site_settings, **colours)))


@pytest.mark.parametrize(
    "colours", [{"primary": "#FDE68A"}, {"secondary": "#FFF3B0"}, {"accent": "#0A0A0A"}]
)
def test_no_warning_for_what_the_pages_correct(site_settings, colours):
    """With these colours the stylesheets write in a tone that can be read."""
    assert readability.of_club(with_colours(site_settings, **colours)) == []


def test_a_contrast_under_the_minimum_is_never_rounded_up(site_settings):
    # 4.48:1 on white.
    active = with_colours(site_settings, text_muted="#777777", surface_alt="#FFFFFF")

    (spot,) = [s for s in readability.of_club(active) if s.name == "Secondary text"]

    assert float(spot.ratio) < 4.5


def test_the_numbers_follow_the_language(site_settings):
    (spot, *_) = readability.of_club(with_colours(site_settings, text_primary="#999999"))

    with override("it"):
        assert "4,5:1" in str(spot)
    with override("en"):
        assert "4.5:1" in str(spot)


# -- The page of the themes -----------------------------------------------------


def test_the_card_lists_the_weak_texts_of_the_theme(admin, site_settings):
    terra = Theme.objects.get(slug="terra")
    terra.manifest["tokens"]["light"]["accent-text"] = "#F2C94C"
    terra.save()

    card = re.search(r'<li [^>]*id="theme-terra".*?</div>\s*</li>', page_of(admin), re.S).group()

    assert WARNING in card
    assert "Highlighted text" in card


def test_the_page_warns_about_the_colours_of_the_club(admin, site_settings):
    with_colours(site_settings)
    assert "“Ours”" not in page_of(admin)

    with_colours(site_settings, text_primary="#999999")
    assert "“Ours”" in page_of(admin)


# -- Where the colours are saved ------------------------------------------------


def save_settings(admin, site_settings, **values):
    address = reverse(
        "wagtailsettings:edit", args=["website", "sitesettings", site_settings.site_id]
    )
    form = admin.get(address).context["form"]
    data = {
        name: value
        for name in form.fields
        if (value := form[name].value()) not in (None, False)
    }
    return admin.post(address, data | values, follow=True).content.decode()


def test_the_settings_warn_and_save(admin, site_settings):
    pale = ColorSchemeFactory(name="Pale", **(GOOD | {"text_primary": "#999999"}))

    page = save_settings(admin, site_settings, color_scheme=pale.pk)

    assert WARNING in page
    assert "“Pale”" in page
    site_settings.refresh_from_db()
    assert site_settings.color_scheme == pale


def test_the_settings_say_nothing_about_good_colours(admin, site_settings):
    good = ColorSchemeFactory(name="Good", **GOOD)

    assert WARNING not in save_settings(admin, site_settings, color_scheme=good.pk)


@pytest.mark.parametrize(
    ("appearance", "is_dark", "said"),
    [
        ("dark", False, "the site stays light"),
        ("light", True, "the site stays dark"),
        ("light", False, ""),
        ("dark", True, ""),
        ("auto", False, ""),
        ("auto", True, ""),
    ],
)
def test_the_settings_say_that_the_scheme_decides_between_light_and_dark(
    admin, site_settings, appearance, is_dark, said
):
    scheme = ColorSchemeFactory(name="Ours", **GOOD, is_dark_mode=is_dark)

    page = save_settings(admin, site_settings, appearance=appearance, color_scheme=scheme.pk)

    assert ("the site stays" in page) == bool(said)
    assert said in page
    site_settings.refresh_from_db()
    assert (site_settings.appearance, site_settings.color_scheme) == (appearance, scheme)


@pytest.mark.parametrize("appearance", ["light", "dark"])
def test_without_a_scheme_the_choice_counts(admin, site_settings, appearance):
    assert "the site stays" not in save_settings(admin, site_settings, appearance=appearance)


@pytest.mark.parametrize("used", [False, True])
def test_the_colour_scheme_warns_and_saves(admin, site_settings, used):
    scheme = ColorSchemeFactory(name="Ours", **GOOD)
    if used:
        site_settings.color_scheme = scheme
        site_settings.save()
    address = reverse("wagtailsnippets_website_colorscheme:edit", args=[scheme.pk])

    page = admin.post(address, {"name": "Ours", **GOOD, "text_primary": "#999999"}, follow=True)

    assert WARNING in page.content.decode()
    scheme.refresh_from_db()
    assert scheme.text_primary == "#999999"


def test_a_new_colour_scheme_warns_too(admin, site_settings):
    address = reverse("wagtailsnippets_website_colorscheme:add")

    page = admin.post(address, {"name": "New", **GOOD, "text_muted": "#BBBBBB"}, follow=True)

    assert WARNING in page.content.decode()
    assert ColorScheme.objects.filter(name="New").exists()


def test_a_name_in_the_warning_cannot_bring_html(admin, site_settings):
    pale = ColorSchemeFactory(name="<b>Pale</b>", **(GOOD | {"text_primary": "#999999"}))

    page = save_settings(admin, site_settings, color_scheme=pale.pk)

    assert "“<b>Pale" not in page
