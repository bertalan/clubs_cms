"""Sending the form of the gallery without a photo is an error, not an upload of 0 photos."""

import pytest
from wagtail.models import Page

from apps.website.forms import MultiFileField
from apps.website.models import GalleryPage
from apps.website.models.uploads import PhotoUpload

pytestmark = pytest.mark.django_db


@pytest.fixture()
def url():
    home = Page.objects.filter(depth=2).first()
    page = home.add_child(instance=GalleryPage(title="Gallery", slug="gallery"))
    return page.url + page.reverse_subpage("upload_photo")


def test_the_form_without_a_photo_is_refused(client, active_member, url):
    client.force_login(active_member)

    response = client.post(url, {"title_prefix": "Lake tour"})

    assert response.context["form"].errors == {"photos": ["This field is required."]}
    html = response.content.decode()
    assert "This field is required." in html
    assert "Upload Successful" not in html
    assert not PhotoUpload.objects.exists()


@pytest.mark.parametrize("nothing", [None, []])
def test_a_field_that_is_not_required_accepts_no_file(nothing):
    assert MultiFileField(required=False).clean(nothing) == []
