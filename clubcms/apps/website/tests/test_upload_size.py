"""The form of the gallery promises what the web server accepts, and says when it is too much."""

import re
from pathlib import Path

import pytest
from bs4 import BeautifulSoup
from django.conf import settings
from django.core.files.uploadedfile import SimpleUploadedFile
from wagtail.models import Page

from apps.core.images import MAX_UPLOAD_SIZE
from apps.website.forms import MAX_BATCH_MB, MAX_BATCH_SIZE, PhotoUploadForm
from apps.website.models import GalleryPage

BASE = Path(settings.BASE_DIR)
MB = 1024 * 1024


@pytest.mark.parametrize("name", ["nginx.conf", "clubs.betabi.it/nginx.conf"])
def test_nginx_accepts_what_the_form_promises(name):
    [limit] = re.findall(r"client_max_body_size (\d+)M;", (BASE / "deploy" / name).read_text())

    # 1 MB for the names of the files and the rest of the form.
    assert int(limit) == MAX_BATCH_MB + 1
    # The limits of a demo site, when its .env does not change them.
    assert int(limit) > settings.DEMO_PHOTO_MAX_MB * settings.DEMO_UPLOAD_MAX_FILES


def test_the_form_says_all_its_limits():
    text = str(PhotoUploadForm().fields["photos"].help_text)

    assert f"up to {MAX_BATCH_SIZE} images" in text
    assert f"{MAX_UPLOAD_SIZE // MB} MB each" in text
    assert f"{MAX_BATCH_MB} MB in all" in text


def photos(*sizes):
    files = [SimpleUploadedFile("p.jpg", b"", content_type="image/jpeg") for _ in sizes]
    for file, size in zip(files, sizes):
        file.size = size * MB
    return files


def errors(*sizes):
    form = PhotoUploadForm(data={}, files={"photos": photos(*sizes)})
    form.is_valid()
    return " ".join(form.errors["photos"])


@pytest.mark.django_db
def test_photos_that_are_too_large_together_are_refused():
    assert f"larger than {MAX_BATCH_MB} MB in all" in errors(7, 7, 7)
    assert "in all" not in errors(10, 10)  # these are not photos: another error


@pytest.mark.django_db
@pytest.mark.parametrize("demo, limit", [(False, 20), (True, 5 * 6)])
def test_the_browser_gets_the_limit_and_the_message(client, active_member, settings, demo, limit):
    """What static/js/upload-size.js reads from the page."""
    settings.DEMO_SITE = demo
    settings.DEMO_PHOTO_MAX_MB, settings.DEMO_UPLOAD_MAX_FILES = 5, 6
    home = Page.objects.filter(depth=2).first()
    page = home.add_child(instance=GalleryPage(title="Gallery", slug="gallery"))
    client.force_login(active_member)

    html = client.get(page.url + page.reverse_subpage("upload_photo")).content.decode()

    soup = BeautifulSoup(html, "html.parser")
    [field] = soup.select("input[type=file][name=photos]")
    assert field["data-max-bytes"] == str(limit * MB)
    assert f"larger than {limit} MB in all" in field["data-too-large"]
    [script] = [tag for tag in soup.find_all("script", src=True) if "upload-size" in tag["src"]]
    assert script["type"] == "module"
    assert (BASE / "static" / "js" / "upload-size.js").is_file()
