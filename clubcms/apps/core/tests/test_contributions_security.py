"""Contributions: who may submit, what is stored, and the cover image."""

import io
from datetime import timedelta
from pathlib import Path

import pytest
from django.conf import settings
from django.core.files.uploadedfile import SimpleUploadedFile
from django.utils import timezone
from PIL import Image
from wagtail.images import get_image_model
from wagtail.models import Page

from apps.core.images import has_gps
from apps.core.models import ContributionPage, ContributionsPage
from apps.factories import ProductFactory, tagged_photo
from apps.website.models import (
    EventDetailPage,
    EventsPage,
    NewsIndexPage,
    NewsPage,
    SentNewsletter,
)
from apps.website.signals import on_news_page_published

pytestmark = pytest.mark.django_db

WagtailImage = get_image_model()
SCRIPT = "<script>alert(1)</script>"


@pytest.fixture()
def home():
    return Page.objects.get(depth=2)


@pytest.fixture()
def contributions(home):
    return home.add_child(
        instance=ContributionsPage(title="Contributions", slug="contributions")
    )


@pytest.fixture()
def news_index(home):
    return home.add_child(instance=NewsIndexPage(title="News", slug="news"))


@pytest.fixture()
def events_page(home):
    return home.add_child(instance=EventsPage(title="Events", slug="events"))


def _cover(content=None, name="IMG_Rossi_home.jpg"):
    return SimpleUploadedFile(name, content or tagged_photo())


def _news(**data):
    return {"title": "Big news", "intro": "Short", "body": "Long", **data}


def _event(**data):
    return {
        "title": "Rally",
        "intro": "Short",
        "body": "Long",
        "start_date": "2027-06-15T10:00",
        **data,
    }


def _files(root):
    return {path for path in Path(root).rglob("*") if path.is_file()}


# ---------------------------------------------------------------------------
# Who may submit
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("path", ["", "story/", "news/", "event/", "unknown/"])
@pytest.mark.parametrize("method", ["get", "post"])
def test_only_active_members_submit(client, contributions, inactive_user, path, method):
    client.force_login(inactive_user)

    response = getattr(client, method)(f"{contributions.url}submit/{path}")

    assert response.status_code == 403
    assert "Access denied. Active membership is required." in response.content.decode()


def test_expired_member_creates_nothing(client, contributions, active_member):
    active_member.membership_expiry = timezone.localdate() - timedelta(days=1)
    active_member.save()
    client.force_login(active_member)

    client.post(
        f"{contributions.url}submit/story/",
        {"contribution_type": "story", "title": "Trip", "body": "Text"},
    )

    assert not ContributionPage.objects.exists()


def test_the_list_stays_open_without_links_to_the_form(
    client, contributions, inactive_user, active_member
):
    submit_url = contributions.url + "submit/"

    client.force_login(inactive_user)
    response = client.get(contributions.url)
    assert response.status_code == 200
    assert f'href="{submit_url}"' not in response.content.decode()

    client.force_login(active_member)
    assert f'href="{submit_url}"' in client.get(contributions.url).content.decode()


# ---------------------------------------------------------------------------
# User text
# ---------------------------------------------------------------------------


def test_body_is_escaped_text(client, contributions, active_member):
    client.force_login(active_member)

    client.post(
        f"{contributions.url}submit/story/",
        {
            "contribution_type": "story",
            "title": "Trip",
            # Browsers send \r\n
            "body": f"One {SCRIPT}\r\nTwo & three\r\n\r\n<img src=x onerror=alert(1)>",
        },
    )

    page = ContributionPage.objects.get()
    html = page.body[0].value.source
    assert html.split() == [
        "<p>One",
        "&lt;script&gt;alert(1)&lt;/script&gt;<br>Two",
        "&amp;",
        "three</p>",
        "<p>&lt;img",
        "src=x",
        "onerror=alert(1)&gt;</p>",
    ]
    page.save_revision().publish()
    content = client.get(page.url).content.decode()
    assert SCRIPT not in content and "<img src=x" not in content


def test_event_place_is_escaped_in_the_map_popup(client, events_page):
    # The popup is HTML built in JavaScript: escaping for the string is not enough.
    event = events_page.add_child(
        instance=EventDetailPage(
            title="Rally",
            slug="rally",
            start_date=timezone.now(),
            location_name="<img src=x onerror=alert(1)>",
            location_address="<img src=y onerror=alert(2)>",
            location_coordinates="45.5,9.25",
        )
    )

    content = client.get(event.url).content.decode()

    assert "bindPopup" in content
    assert "\\u003Cimg src" not in content
    assert content.count("\\u0026lt\\u003Bimg src") == 2


def test_news_intro_is_escaped_in_the_automatic_newsletter(news_index):
    # strip_tags leaves a tag without the final ">".
    intro = "Hello <img src=x onerror=alert(1) "
    page = news_index.add_child(instance=NewsPage(title="N", slug="n", intro=intro))

    on_news_page_published(NewsPage, page)

    html = SentNewsletter.objects.get().body[0].value.source
    assert "&lt;img" in html and "<img" not in html


# ---------------------------------------------------------------------------
# Cover image
# ---------------------------------------------------------------------------


def test_cover_image_is_clean_and_does_not_show_the_original_name(
    client, contributions, news_index, active_member
):
    client.force_login(active_member)

    client.post(f"{contributions.url}submit/news/", _news(cover_image=_cover()))

    cover = NewsPage.objects.get().cover_image
    assert cover.title == "Big news"
    assert cover.uploaded_by_user == active_member
    assert "Rossi" not in cover.file.name
    with cover.file.open("rb") as photo:
        content = photo.read()
    assert not has_gps(io.BytesIO(content))
    assert b"Tagged Camera" not in content
    draft = NewsPage.objects.get().get_latest_revision_as_object()
    assert draft.cover_image == cover


def test_event_has_a_cover_image_too(client, contributions, events_page, active_member):
    client.force_login(active_member)

    client.post(f"{contributions.url}submit/event/", _event(cover_image=_cover()))

    assert EventDetailPage.objects.get().cover_image.title == "Rally"


def _gif():
    buf = io.BytesIO()
    Image.new("RGB", (4, 4)).save(buf, format="GIF")
    return buf.getvalue()


@pytest.mark.parametrize(
    "content",
    [_gif(), tagged_photo() + b"\0" * 10 * 1024 * 1024],
    ids=["gif", "over 10 MB"],
)
def test_refused_cover_image_is_a_form_error(
    client, contributions, news_index, active_member, content
):
    client.force_login(active_member)

    response = client.post(
        f"{contributions.url}submit/news/", _news(cover_image=_cover(content))
    )

    assert response.context["form"].errors["cover_image"]
    assert not NewsPage.objects.exists() and not WagtailImage.objects.exists()


@pytest.mark.parametrize("page_type", ["news", "event"])
def test_without_the_upload_privilege_the_cover_image_is_ignored(
    client, contributions, news_index, events_page, active_member, page_type
):
    active_member.products.set([ProductFactory(grants_upload=False)])
    client.force_login(active_member)
    url = f"{contributions.url}submit/{page_type}/"

    assert 'name="cover_image"' not in client.get(url).content.decode()
    data = {"news": _news, "event": _event}[page_type](cover_image=_cover())
    assert client.post(url, data).status_code == 302

    page = {"news": NewsPage, "event": EventDetailPage}[page_type].objects.get()
    assert page.cover_image is None
    assert not WagtailImage.objects.exists()


@pytest.mark.parametrize("page_type,data", [("news", _news()), ("event", _event())])
def test_failed_submission_leaves_no_image(
    client, contributions, active_member, page_type, data
):
    """The section is missing: the submission cannot be saved."""
    client.force_login(active_member)
    public_files = _files(settings.MEDIA_ROOT)

    client.post(
        f"{contributions.url}submit/{page_type}/", {**data, "cover_image": _cover()}
    )

    assert not WagtailImage.objects.exists()
    assert _files(settings.MEDIA_ROOT) == public_files


def test_page_that_cannot_be_saved_leaves_no_image(
    client, contributions, news_index, active_member, monkeypatch
):
    def fail(self, **kwargs):
        raise RuntimeError("no page")

    monkeypatch.setattr(NewsIndexPage, "add_child", fail)
    client.force_login(active_member)
    public_files = _files(settings.MEDIA_ROOT)

    with pytest.raises(RuntimeError):
        client.post(f"{contributions.url}submit/news/", _news(cover_image=_cover()))

    assert not WagtailImage.objects.exists()
    assert _files(settings.MEDIA_ROOT) == public_files
