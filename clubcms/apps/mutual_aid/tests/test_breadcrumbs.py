"""The pages of a helper have one breadcrumb, which ends with the page itself."""

import pytest
from bs4 import BeautifulSoup

from apps.factories import ClubUserFactory
from apps.members.tests.test_breadcrumbs import trail_of
from apps.mutual_aid.tests.test_areas import add_helpers
from apps.mutual_aid.tests.test_who_sees_helpers import NEXT_YEAR, aid_page

__all__ = ["aid_page"]  # fixture

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("all_functions_on")]


@pytest.mark.parametrize("address, title", [("", "Tom & Ada"), ("contact/", "Request Help")])
def test_there_is_one_trail_to_the_page(client, aid_page, address, title):
    [helper] = add_helpers(1, display_name="Tom & Ada")
    client.force_login(ClubUserFactory(membership_expiry=NEXT_YEAR))

    response = client.get(f"{aid_page.url}helper/{helper.pk}/{address}")

    assert trail_of(response) == (
        [
            ("Home", "/en/", "1", None),
            ("Mutual aid", aid_page.url, "2", None),
            (title, None, "3", "page"),
        ],
        title,
    )
    soup = BeautifulSoup(response.content, "html.parser")
    assert len(soup.select("nav[aria-label=Breadcrumb]")) == 1
    if address:
        assert soup.select(f"a[href='{aid_page.url}helper/{helper.pk}/']")
