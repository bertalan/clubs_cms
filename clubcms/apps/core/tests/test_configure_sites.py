"""``configure_sites`` writes where the site answers: the pages and the emails read it there."""

import pytest
from django.contrib.sites.models import Site
from django.core.management import call_command
from wagtail.models import Page
from wagtail.models import Site as WagtailSite

pytestmark = pytest.mark.django_db


def configured(**options):
    call_command("configure_sites", **options)
    site = WagtailSite.objects.get(is_default_site=True)
    return Site.objects.get(pk=1).domain, site.hostname, site.port


def test_a_site_online_has_the_first_domain_of_the_settings(settings):
    settings.ALLOWED_HOSTS = ["localhost", "club.example", "www.club.example"]

    assert configured() == ("club.example", "club.example", 443)
    assert configured(domain="other.example") == ("other.example", "other.example", 443)


def test_your_own_computer_has_a_port():
    assert configured(domain="localhost:8888") == ("localhost:8888", "localhost", 8888)
    assert Page.objects.get(depth=2).full_url.startswith("http://localhost:8888/")


def test_without_a_domain_nothing_changes(settings):
    before = configured(domain="club.example")
    settings.ALLOWED_HOSTS = ["*"]

    assert configured() == before
