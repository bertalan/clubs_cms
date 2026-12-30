"""``populate_board_photos`` changes the page of the board only with --apply."""

import json
from io import StringIO

import pytest
from django.core.management import call_command
from PIL import Image as Picture
from wagtail.images import get_image_model
from wagtail.models import Page

from apps.core.management.commands import populate_board_photos
from apps.website.models import BoardPage

FIRST, SECOND = [entry["name"] for entry in populate_board_photos.PORTRAITS[:2]]


@pytest.fixture()
def board(db):
    """As the demo writes it."""
    members = [{"name": FIRST, "photo": None}, {"name": "Somebody else", "photo": None}]
    body = [{"type": "team_grid", "value": {"columns": 3, "members": members}}]
    page = BoardPage(title="Board", slug="board", body=json.dumps(body))
    return Page.objects.get(depth=2).add_child(instance=page)


@pytest.fixture()
def downloads(monkeypatch):
    """The addresses that were asked. The answer is always the same small photo."""
    asked = []

    def urlretrieve(url, path):
        asked.append(url)
        Picture.new("RGB", (10, 10)).save(path, "JPEG")

    monkeypatch.setattr(populate_board_photos.urllib.request, "urlretrieve", urlretrieve)
    return asked


def run(*args):
    out = StringIO()
    call_command("populate_board_photos", *args, stdout=out, stderr=out)
    return out.getvalue()


def photos_of(board):
    board.refresh_from_db()
    return [member["photo"] for member in board.body.raw_data[0]["value"]["members"]]


def test_without_apply_it_only_lists(board, downloads):
    output = run()

    assert downloads == []
    assert not get_image_model().objects.exists()
    assert photos_of(board) == [None, None]
    assert not board.revisions.exists()
    assert f"Would download and attach a photo: {FIRST}" in output
    assert SECOND not in output  # not in the page
    assert "Nothing was changed" in output
    assert "--apply" in output


def test_with_apply_the_member_has_a_photo(board, downloads):
    output = run("--apply")

    image = get_image_model().objects.get(title=FIRST)
    assert photos_of(board) == [image.pk, None]
    assert "Nothing was changed" not in output

    assert "Nothing to do" in run()
