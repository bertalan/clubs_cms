"""The time zones of "My account" are places that a browser knows."""

import pytest
from bs4 import BeautifulSoup
from django.urls import reverse

pytestmark = pytest.mark.django_db


def test_the_list_has_only_places(admin_client):
    """At "localtime" the script of the page stops, and the names after it stay untranslated."""
    page = BeautifulSoup(admin_client.get(reverse("wagtailadmin_account")).content, "html.parser")

    zones = {option["value"] for option in page.select("[name$=current_time_zone] option")}

    assert {"Europe/Rome", "America/New_York", "UTC"} <= zones
    assert not zones & {"localtime", "Factory", "posixrules"}
