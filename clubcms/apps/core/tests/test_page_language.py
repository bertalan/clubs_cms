"""The page tells screen readers which language it is written in (WCAG 3.1.1)."""

import pytest


@pytest.mark.django_db
@pytest.mark.parametrize("language", ["en", "it", "de", "fr", "es"])
def test_page_declares_its_own_language(client, language):
    response = client.get(f"/{language}/account/login/")

    assert f'<html lang="{language}"' in response.content.decode()
