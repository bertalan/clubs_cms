"""A request sets the language of the thread: it must not reach the next test."""

import pytest
from django.utils.translation import get_language


@pytest.mark.django_db
@pytest.mark.parametrize("turn", ["first", "second"])
def test_each_test_starts_in_the_default_language(client, turn):
    assert get_language() == "en"

    client.get("/it/")

    assert get_language() == "it"
