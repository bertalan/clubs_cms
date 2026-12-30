"""Whoever tries the demo can open any page in the admin and publish it."""

import re
from io import StringIO

import pytest
from django import forms
from django.core.management import call_command
from django.urls import reverse
from wagtail import blocks
from wagtail.fields import StreamField
from wagtail.models import Page
from wagtail.test.utils.form_data import querydict_from_html

from apps.core.demo import data_en, data_it
from apps.core.demo.loader import PAGE_TYPE_MAP
from apps.factories import ClubUserFactory
from apps.website.models import HomePage


@pytest.fixture()
def demo(db, settings, tmp_path):
    settings.MEDIA_ROOT = tmp_path / "media"
    settings.MEDIA_ROOT.mkdir()
    call_command("build_demo_db", verbosity=0)
    for options in (["--lang=en", "--primary", "--flush"], ["--lang=it"]):
        call_command("load_demo", "--apply", *options, stdout=StringIO())


def sent(block, value, name):
    """What the browser sends for a block. JavaScript makes its fields, so they are not in the HTML."""
    if isinstance(block, blocks.StreamBlock | blocks.ListBlock):
        children = value.bound_blocks if isinstance(block, blocks.ListBlock) else value
        data = {f"{name}-count": len(children)}
        for number, child in enumerate(children):
            one = f"{name}-{number}"
            data |= {f"{one}-id": child.id or "", f"{one}-order": number, f"{one}-deleted": ""}
            if isinstance(block, blocks.StreamBlock):
                data[f"{one}-type"] = child.block_type
            data |= sent(child.block, child.value, f"{one}-value")
        return data
    if isinstance(block, blocks.StructBlock):
        data = {}
        for child_name, child in block.child_blocks.items():
            data |= sent(child, value.get(child_name), f"{name}-{child_name}")
        return data
    if isinstance(block, blocks.StaticBlock):
        return {}
    widget = block.field.widget
    value = widget.format_value(block.field.prepare_value(block.value_for_form(value)))
    if isinstance(widget, forms.CheckboxInput):
        return {name: "on"} if value else {}
    if isinstance(value, list):  # of a <select>
        [value] = value or [""]
    return {name: "" if value is None else value}


def errors_in_the_form(client, user, page):
    html = client.get(reverse("wagtailadmin_pages:edit", args=[page.pk])).content.decode()
    data = querydict_from_html(html, form_id="page-edit-form")
    for field in page._meta.get_fields():
        if isinstance(field, StreamField):
            value = getattr(page, field.name)
            for name, text in sent(value.stream_block, value, field.name).items():
                data[name] = text
    form_class = page.get_edit_handler().get_form_class()
    form = form_class(data, instance=page, parent_page=page.get_parent(), for_user=user)
    if form.is_valid():
        return None
    fields = {
        name: [error.as_json_data() if hasattr(error, "as_json_data") else error for error in errors]
        for name, errors in form.errors.as_data().items()
    }
    return fields, [formset.errors for formset in form.formsets.values() if any(formset.errors)]


def unknown_names(block, value, where):
    """What the data gives to a field that the block does not have: nobody would see it."""
    if isinstance(block, blocks.StreamBlock):
        for item in value:
            name = f"{where} > {item['type']}"
            yield from unknown_names(block.child_blocks[item["type"]], item["value"], name)
    elif isinstance(block, blocks.ListBlock):
        for item in value:
            yield from unknown_names(block.child_block, item, where)
    elif isinstance(block, blocks.StructBlock):
        for name, item in value.items():
            if name in block.child_blocks:
                yield from unknown_names(block.child_blocks[name], item, f"{where} > {name}")
            else:
                yield f"{where} > {name}"


@pytest.mark.parametrize("data", [data_en.DATA, data_it.DATA], ids=["en", "it"])
def test_the_blocks_of_the_demo_have_every_field_of_the_data(data):
    unknown = []
    for row in data["pages"]:
        model = PAGE_TYPE_MAP[row["page_type"]]
        for name, value in row.get("fields", {}).items():
            field = None if name.startswith("_") else model._meta.get_field(name)
            if isinstance(field, StreamField):
                unknown += unknown_names(field.stream_block, value, row["slug"])

    assert unknown == []


def test_every_page_of_the_demo_can_be_published(demo, client):
    user = ClubUserFactory(is_staff=True, is_superuser=True)
    client.force_login(user)
    pages = [page.specific for page in Page.objects.filter(depth__gt=1)]
    assert {page.locale.language_code for page in pages} == {"en", "it"}

    refused = {str(page.url): errors_in_the_form(client, user, page) for page in pages}

    assert {url: errors for url, errors in refused.items() if errors} == {}


def test_the_home_shows_its_numbers_and_leads_to_the_membership_page(demo, client):
    """Whatever the language of the browser: the page has its own."""
    for language, path in {"en": "/en/membership/", "it": "/it/diventa-socio/"}.items():
        home = HomePage.objects.get(locale__language_code=language)
        assert not home.has_unpublished_changes
        for version in (home, home.get_latest_revision_as_object()):
            [cta] = [block.value for block in version.body if block.block_type == "cta"]
            assert cta["button_link"].url == path and not cta["button_url"]

        html = client.get(home.url, headers={"accept-language": "de"}).content.decode()

        assert re.findall(r">\s*(250\+|37|50\+|12)\s*<", html) == ["250+", "37", "50+", "12"]
        [button] = re.findall(r'<a [^>]*class="btn btn-primary page-home__spotlight[^>]*>', html)
        assert f'href="{path}"' in button and "target=" not in button
        assert client.get(path, headers={"accept-language": "de"}).status_code == 200
