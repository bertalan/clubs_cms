"""The public never learns the real name behind an author's display name."""

import pytest
from wagtail.models import Page

from apps.core.models import SearchPage
from apps.factories import ClubUserFactory
from apps.website.models import NewsIndexPage, NewsPage

pytestmark = pytest.mark.django_db


@pytest.fixture()
def home():
    return Page.objects.get(depth=2)


@pytest.fixture()
def article(home):
    author = ClubUserFactory(
        username="login1",
        first_name="Mario",
        last_name="Rossini",
        display_name="Falcon",
        show_real_name_to_members=True,
    )
    index = home.add_child(instance=NewsIndexPage(title="News", slug="news"))
    return index.add_child(instance=NewsPage(title="Rally", slug="rally", author=author))


@pytest.mark.parametrize("url", ["/feed/rss/", "/feed/atom/", None])
def test_feeds_and_article_give_the_display_name(client, article, url):
    content = client.get(url or article.url, follow=True).content.decode()

    assert "Falcon" in content
    assert "Rossini" not in content and "login1" not in content


def test_search_does_not_tell_who_the_author_is(
    client, home, article, django_capture_on_commit_callbacks
):
    search = home.add_child(instance=SearchPage(title="Search", slug="search-x"))
    with django_capture_on_commit_callbacks(execute=True):
        article.save()

    def found(query):
        return "Rally" in client.get(search.url, {"q": query}).content.decode()

    assert not found("Rossini")
    assert found("Falcon")
