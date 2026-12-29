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


@pytest.mark.parametrize("value", ["127.0.0.1", "::1", "172.30.57.0/24", "2001:db8::/32"])
def test_an_address_or_a_network_is_a_good_proxy(settings, value):
    settings.TRUSTED_PROXY_IPS = [value]

    assert checks.trusted_proxies_are_usable(None) == []


@pytest.mark.parametrize("value", ["nginx", "10.0.0.5/24", "10.0.0.0/99", "10.0.0.5:80"])
def test_a_proxy_that_cannot_be_read_is_an_error(settings, value):
    settings.TRUSTED_PROXY_IPS = ["127.0.0.1", value]

    (error,) = checks.trusted_proxies_are_usable(None)

    assert error.id == "core.E002"
    assert value.split("/")[0] in error.msg


@pytest.mark.parametrize(("debug", "ids"), [(False, ["core.W001"]), (True, [])])
def test_production_needs_a_proxy(settings, debug, ids):
    settings.DEBUG = debug
    settings.TRUSTED_PROXY_IPS = []

    assert [warning.id for warning in checks.trusted_proxies_are_usable(None)] == ids


@pytest.mark.parametrize(
    ("debug", "sender", "ids"),
    [(False, "", ["core.W002"]), (False, "info@club.org", []), (True, "", [])],
)
def test_production_needs_a_sender(settings, monkeypatch, debug, sender, ids):
    settings.DEBUG = debug
    settings.DEFAULT_FROM_EMAIL = "noreply@club.org"
    monkeypatch.setenv("DEFAULT_FROM_EMAIL", sender)

    warnings = checks.sender_is_set(None)

    assert [warning.id for warning in warnings] == ids
    assert all("noreply@club.org" in warning.msg for warning in warnings)


@pytest.mark.parametrize("language", ["en", "it"])
def test_a_language_of_the_site_is_good_for_the_emails(settings, language):
    settings.MEMBER_EMAIL_LANGUAGE = language

    assert checks.member_email_language_is_known(None) == []


@pytest.mark.parametrize("language", ["pt", "IT", "italiano"])
def test_a_language_the_site_does_not_have_is_an_error(settings, language):
    settings.MEMBER_EMAIL_LANGUAGE = language

    (error,) = checks.member_email_language_is_known(None)

    assert error.id == "core.E003"
    assert language in error.msg
    assert "en, it, de, fr, es" in error.hint


@pytest.mark.parametrize("hours, ids", [(1, []), (0, ["core.E004"]), (-48, ["core.E004"])])
def test_an_age_limit_that_stops_every_notification_is_an_error(settings, hours, ids):
    settings.NOTIFICATION_MAX_AGE_HOURS = hours

    errors = checks.notification_age_limit_is_positive(None)

    assert [error.id for error in errors] == ids


def test_django_runs_the_checks():
    from django.core.checks.registry import registry

    assert {
        checks.private_media_is_not_public,
        checks.trusted_proxies_are_usable,
        checks.sender_is_set,
        checks.member_email_language_is_known,
        checks.notification_age_limit_is_positive,
    } <= set(registry.get_checks())
