"""The table of the themes and how it follows the folders."""

import json
import shutil
from io import StringIO

import pytest
from django.core.management import CommandError, call_command
from django.utils.translation import override
from wagtail.models import Site

from apps.core.theming import registry, sync
from apps.core.theming.models import Theme
from apps.website.models import SiteSettings

WRONG_COLOUR = {'"#C46A1B"': '"red"'}


@pytest.fixture()
def no_rows(db):
    """A site that has just got the table."""
    Theme.objects.all().delete()


def rows(**filters):
    return set(Theme.objects.filter(**filters).values_list("slug", flat=True))


def use(slug):
    site = Site.objects.get(is_default_site=True)
    SiteSettings.objects.update_or_create(site=site, defaults={"theme": slug})
    return site


# -- After migrate --------------------------------------------------------------


def test_migrate_fills_the_table_and_every_theme_is_on(db):
    bundled = set(registry.installed().themes)

    assert bundled
    assert rows() == rows(is_enabled=True) == bundled
    assert not Theme.objects.exclude(origin=Theme.Origin.FOLDER)


def test_the_row_gives_the_same_theme_as_the_folder(db):
    for slug, theme in registry.installed().themes.items():
        row = Theme.objects.get(slug=slug)

        assert row.is_usable
        assert row.definition.tokens == theme.tokens
        assert row.definition.legacy_css == theme.legacy_css


def test_the_first_time_all_the_themes_are_on(no_rows, make_theme):
    make_theme("one", css="")
    make_theme("two", css="", changes=WRONG_COLOUR)

    sync.sync()

    assert rows(is_enabled=True) == {"one", "two"}


def test_a_later_theme_arrives_off(db, make_theme):
    make_theme("sunrise", css="")

    sync.sync()

    assert not Theme.objects.get(slug="sunrise").is_enabled


def test_the_choices_of_the_staff_stay(db, make_theme):
    make_theme("one", css="")
    make_theme("two", css="")
    sync.sync()
    Theme.objects.filter(slug="one").update(is_enabled=True)
    folder = make_theme("three", css="")
    (folder.parent / "one" / "theme.toml").write_text("contract = 2")

    sync.sync()

    assert rows(is_enabled=True) >= {"one"}
    assert not rows(is_enabled=True) & {"two", "three"}


# -- Folders that change --------------------------------------------------------


def test_a_changed_manifest_reaches_the_table(db, make_theme):
    folder = make_theme("sunrise", css="")
    sync.sync()
    path = folder / "theme.toml"
    path.write_text(path.read_text().replace("#C46A1B", "#123456"))

    sync.sync()

    colours = Theme.objects.get(slug="sunrise").definition.tokens["light"]
    assert colours["accent"] == "#123456"


def test_a_missing_folder_keeps_the_row_and_comes_back(db, make_theme):
    folder = make_theme("sunrise", css="")
    make_theme("other", css="")
    sync.sync()
    Theme.objects.filter(slug="sunrise").update(is_enabled=True)
    kept = folder.with_name("_kept")
    folder.rename(kept)

    sync.sync()
    row = Theme.objects.get(slug="sunrise")
    assert (row.is_missing, row.is_usable, row.is_enabled) == (True, False, True)
    assert row.problem

    kept.rename(folder)
    sync.sync()
    row = Theme.objects.get(slug="sunrise")
    assert (row.is_missing, row.is_usable, row.is_enabled) == (False, True, True)
    assert not row.problem


def test_a_broken_folder_is_written_with_its_errors(db, make_theme, caplog):
    make_theme("good", css="")
    make_theme("bad", css="", changes=WRONG_COLOUR)

    sync.sync()

    row = Theme.objects.get(slug="bad")
    assert row.errors == ["tokens.light.accent: invalid value 'red'"]
    assert not row.is_usable
    assert row.problem
    assert Theme.objects.get(slug="good").is_usable
    assert "bad: tokens.light.accent: invalid value 'red'" in caplog.text


def test_a_folder_with_an_impossible_name_does_not_stop_the_others(db, make_theme):
    make_theme("good", css="")
    make_theme("A name with spaces, longer than any slug", css=None)

    sync.sync()

    assert Theme.objects.get(slug="good").is_usable
    assert not Theme.objects.filter(slug__contains=" ").exists()


def test_the_folder_with_a_double_name_does_not_break_the_first(
    db, make_theme, settings, tmp_path
):
    first = make_theme("twin", css="")
    second = tmp_path / "more"
    shutil.copytree(first, second / "twin")
    settings.THEME_DIRS = [first.parent, second]

    sync.sync()

    assert Theme.objects.get(slug="twin").is_usable


def test_without_any_folder_the_table_stays_as_it_is(db, settings, tmp_path, caplog):
    before = rows(is_missing=False)
    settings.THEME_DIRS = [tmp_path / "not mounted"]

    sync.sync()

    assert rows(is_missing=False) == before
    assert "No theme" in caplog.text


def test_an_uploaded_theme_does_not_follow_the_folders(db, make_theme):
    make_theme("mine", css="")
    Theme.objects.create(slug="mine", origin=Theme.Origin.UPLOADED, manifest={"a": 1})
    Theme.objects.create(slug="alone", origin=Theme.Origin.UPLOADED)

    sync.sync()

    assert Theme.objects.get(slug="mine").manifest == {"a": 1}
    assert not Theme.objects.get(slug="alone").is_missing


def test_nothing_is_written_when_nothing_changed(db, django_assert_num_queries):
    with django_assert_num_queries(1):
        assert sync.changes() == []


# -- A row ----------------------------------------------------------------------


def test_a_row_that_no_longer_follows_the_contract_is_not_usable(db, caplog):
    row = Theme.objects.get(slug="zen")
    row.manifest["tokens"]["light"]["brand"] = "}</style><script>"
    row.save()

    row = Theme.objects.get(slug="zen")

    assert row.definition is None
    assert not row.is_usable
    assert "zen" in caplog.text


def test_a_theme_of_values_only_waits_for_the_common_stylesheet(db, make_theme):
    make_theme("values")
    sync.sync()

    row = Theme.objects.get(slug="values")

    assert not row.is_usable
    assert "common stylesheet" in str(row.problem)


def test_the_label_follows_the_language(db, make_theme):
    make_theme("sunrise", css="", changes={"[description]": 'it = "Alba"\n\n[description]'})
    sync.sync()
    row = Theme.objects.get(slug="sunrise")

    with override("it"):
        assert row.label == "Alba"
    with override("de"):
        assert row.label == row.definition.label["en"]


def test_a_row_without_a_manifest_is_called_by_its_slug(db):
    assert Theme(slug="gone", is_missing=True).label == "gone"


# -- Command --------------------------------------------------------------------


def run(*args):
    out = StringIO()
    call_command("sync_themes", *args, stdout=out)
    return out.getvalue()


def test_the_command_only_shows_what_it_would_do(db, make_theme):
    make_theme("sunrise", css="")

    out = run()

    assert "sunrise: new" in out
    assert "zen: folder missing" in out
    assert "--apply" in out
    assert not Theme.objects.filter(slug="sunrise").exists()


def test_the_command_writes_with_apply(db, make_theme):
    make_theme("sunrise", css="")
    use("sunrise")

    run("--apply")

    assert Theme.objects.get(slug="sunrise").is_usable
    assert Theme.objects.get(slug="zen").is_missing
    assert "nothing to change" in run().lower()


@pytest.mark.parametrize("args", [[], ["--apply"]])
def test_the_command_names_the_site_that_loses_its_theme(db, make_theme, args):
    make_theme("sunrise", css="")
    site = use("zen")

    with pytest.raises(CommandError, match="zen") as caught:
        run(*args)

    assert str(site) in str(caught.value)


def test_the_manifest_is_plain_json(db):
    for row in Theme.objects.all():
        assert json.loads(json.dumps(row.manifest)) == row.manifest
