"""System checks for the settings of a site."""

import pytest

from apps.core import checks


@pytest.fixture()
def folders(settings, tmp_path):
    settings.MEDIA_ROOT = tmp_path / "media"
    settings.STATIC_ROOT = tmp_path / "staticfiles"
    settings.PRIVATE_MEDIA_ROOT = tmp_path / "private_media"
    settings.MEDIA_ROOT.mkdir()
    return settings


def test_a_private_folder_next_to_the_public_ones_is_fine(folders):
    assert checks.private_media_is_not_public(None) == []


@pytest.mark.parametrize("public", ["MEDIA_ROOT", "STATIC_ROOT"])
@pytest.mark.parametrize("inside", ["", "private_media"])
def test_a_private_folder_inside_a_public_one_is_an_error(folders, public, inside):
    folders.PRIVATE_MEDIA_ROOT = getattr(folders, public) / inside

    (error,) = checks.private_media_is_not_public(None)

    assert error.id == "core.E001"
    assert public in error.msg


def test_a_link_into_the_public_folder_is_an_error(folders, tmp_path):
    folders.PRIVATE_MEDIA_ROOT.symlink_to(folders.MEDIA_ROOT)

    assert [error.id for error in checks.private_media_is_not_public(None)] == ["core.E001"]


def test_django_runs_the_checks():
    from django.core.checks.registry import registry

    assert checks.private_media_is_not_public in registry.get_checks()
