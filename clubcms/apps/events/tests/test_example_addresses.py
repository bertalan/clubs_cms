"""The examples of the forms use a domain that belongs to nobody."""

import re

import pytest
from django.conf import settings
from django.utils.translation import override

from apps.events.forms import GuestRegistrationForm


@pytest.mark.django_db
@pytest.mark.parametrize("language", [code for code, name in settings.LANGUAGES])
def test_example_addresses_are_on_example_com(language):
    with override(language):
        html = GuestRegistrationForm().as_p()

    assert set(re.findall(r"[\w.]+@([\w.-]+)", html)) == {"example.com"}
