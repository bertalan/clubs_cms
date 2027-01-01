"""
A draft and its preview show a block as soon as somebody adds it, with nothing in it yet.

The blocks come from the models: a new one is tested without writing anything here.
"""

import json

import pytest
from bs4 import BeautifulSoup
from django.apps import apps
from django.core.serializers.json import DjangoJSONEncoder
from django.urls import reverse
from wagtail.blocks import FieldBlock, ListBlock, StreamBlock, StructBlock
from wagtail.fields import StreamField
from wagtail.models import Page

from apps.core.animations import animation_url
from apps.factories import ClubUserFactory
from apps.website.models import NewsPage, SentNewsletter
from apps.website.render_email import render_newsletter_body_html, render_newsletter_body_text

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("all_functions_on")]


def stream_fields():
    for model in apps.get_models():
        # The newsletter has no templates for its blocks: see render_email.py.
        if model.__module__.startswith("apps.") and model is not SentNewsletter:
            for field in model._meta.local_fields:
                if isinstance(field, StreamField):
                    yield field


def all_blocks():
    """One of each kind: many pages share the same blocks."""
    found = {}
    for field in stream_fields():
        for name, block in field.stream_block.child_blocks.items():
            found.setdefault((name, type(block)), (field, name))
    return found.values()


BLOCKS = list(all_blocks())


def nothing_in(block, rows):
    """What the editor saves for a block without content, with this many rows in each list."""
    if isinstance(block, StructBlock):
        return {name: nothing_in(child, rows) for name, child in block.child_blocks.items()}
    if isinstance(block, ListBlock):
        item = {"type": "item", "id": "row", "value": nothing_in(block.child_block, rows)}
        return [item] * rows
    if isinstance(block, StreamBlock):
        return [
            {"type": name, "value": nothing_in(child, rows)}
            for name, child in block.child_blocks.items()
        ] * rows
    value = block.get_default()
    if value is None and isinstance(block, FieldBlock):
        # As the form of the editor reads it: an empty text, no picture, no number.
        value = block.value_from_form(block.field.to_python(""))
    return block.get_prep_value(value)


def empty(field, name, rows=1):
    block = field.stream_block.child_blocks[name]
    saved = [{"type": name, "id": "block", "value": nothing_in(block, rows)}]
    return json.loads(json.dumps(saved, cls=DjangoJSONEncoder))


def test_the_list_has_the_blocks_of_the_pages():
    assert {"image", "gallery", "hero_slider", "route", "cards_grid"} <= {n for _f, n in BLOCKS}


@pytest.mark.parametrize("rows", [0, 1])
@pytest.mark.parametrize(
    "field, name", BLOCKS, ids=[f"{field.model.__name__}-{name}" for field, name in BLOCKS]
)
def test_a_block_with_nothing_in_it_is_shown(rf, field, name, rows):
    request = rf.get("/")
    request.user = ClubUserFactory()
    [block] = field.stream_block.to_python(empty(field, name, rows))

    html = block.render({"request": request, "page": Page.objects.get(depth=2)})

    soup = BeautifulSoup(html, "html.parser")
    assert not [str(image) for image in soup.select("img") if not image.get("src")]
    assert "None" not in soup.get_text()


@pytest.mark.parametrize("name", SentNewsletter._meta.get_field("body").stream_block.child_blocks)
def test_an_email_with_an_empty_block_is_written(name):
    field = SentNewsletter._meta.get_field("body")
    newsletter = SentNewsletter(subject="News", body=field.to_python(empty(field, name)))

    written = render_newsletter_body_html(newsletter) + render_newsletter_body_text(newsletter)

    assert "None" not in written


def test_the_draft_of_a_page_opens_with_an_image_block_that_has_no_picture(client, settings):
    settings.STAFF_TWO_STEP = "optional"
    client.force_login(ClubUserFactory(is_superuser=True))
    page = Page.objects.get(depth=2).add_child(instance=NewsPage(title="Ride", slug="ride"))
    field = NewsPage._meta.get_field("body")
    page.body = field.to_python(empty(field, "image"))
    page.save_revision()

    answer = client.get(reverse("wagtailadmin_pages:view_draft", args=[page.pk]))

    assert answer.status_code == 200
    assert "Ride" in answer.text


def test_without_a_picture_nothing_moves():
    assert animation_url(None) == ""
