"""The documents of the panel: a list of kinds, and what is already there keeps working."""

import pytest
from django.contrib import admin
from django.core.files.base import ContentFile
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db.models import FileField
from django.urls import reverse
from wagtail.documents import get_document_model
from wagtail.models import Collection

from apps.core.document_forms import KINDS

pytestmark = pytest.mark.django_db

Document = get_document_model()


def file(name):
    return SimpleUploadedFile(name, b"some words")


def form(name=None, title="Statute"):
    data = {"title": title, "collection": Collection.get_first_root_node().pk, "tags": ""}
    return data | ({"file": file(name)} if name else {})


@pytest.fixture
def old():
    """A document of a kind that was allowed before."""
    document = Document(title="Old program", collection=Collection.get_first_root_node())
    document.file.save("old.exe", ContentFile(b"program"))
    return document


@pytest.mark.parametrize("name", ["statute.pdf", "MINUTES.PDF", "route.gpx", "logo.svg", "kit.zip"])
def test_an_ordinary_kind_is_saved(admin_client, name):
    assert admin_client.post(reverse("wagtaildocs:add"), form(name)).status_code == 302
    assert Document.objects.count() == 1


@pytest.mark.parametrize(
    "name", ["program.exe", "page.html", "script.js", "statute.pdf.exe", "nothing"]
)
@pytest.mark.parametrize("url_name", ["wagtaildocs:add", "wagtaildocs_chooser:create"])
def test_another_kind_is_refused(admin_client, url_name, name):
    data = form(name)
    if "chooser" in url_name:
        data = {f"document-chooser-upload-{key}": value for key, value in data.items()}

    answer = admin_client.post(reverse(url_name), data)

    assert "The site does not take files of this kind" in answer.text
    assert not Document.objects.exists()


def test_another_kind_is_refused_when_many_are_sent_together(admin_client):
    answer = admin_client.post(
        reverse("wagtaildocs:add_multiple"),
        {"title": "x", "files[]": file("program.exe")},
        headers={"X-Requested-With": "XMLHttpRequest"},
    )

    assert answer.json()["success"] is False
    assert "The site does not take files of this kind" in answer.json()["error_message"]
    assert not Document.objects.exists()


@pytest.mark.parametrize("url_name", ["wagtaildocs:add", "wagtaildocs:add_multiple"])
def test_the_kinds_are_written_before_the_choice(admin_client, url_name):
    assert ", ".join(KINDS).upper() in admin_client.get(reverse(url_name)).text


def test_an_old_document_of_another_kind_can_change_its_title(admin_client, old):
    address = reverse("wagtaildocs:edit", args=[old.pk])

    assert admin_client.post(address, form(title="Program of 2019")).status_code == 302
    old.refresh_from_db()
    assert old.title == "Program of 2019" and old.file.name.endswith(".exe")


def test_a_new_file_of_that_document_follows_the_list(admin_client, old):
    address = reverse("wagtaildocs:edit", args=[old.pk])

    assert admin_client.post(address, form("new.exe")).status_code == 200
    assert admin_client.post(address, form("new.pdf")).status_code == 302


def test_the_demo_has_the_same_list(settings, admin_client):
    settings.WAGTAILDOCS_DOCUMENT_FORM_BASE = "apps.core.demo.forms.DocumentForm"

    answer = admin_client.post(reverse("wagtaildocs:add"), form("program.exe"))

    assert "The site does not take files of this kind" in answer.text
    assert not Document.objects.exists()


@pytest.mark.parametrize("model", ["wagtaildocs/document", "wagtailimages/image"])
def test_the_django_admin_does_not_take_files(admin_client, model):
    """Its forms do not know the kinds of documents nor the limits of the photos."""
    assert admin_client.get(f"/django-admin/{model}/", follow=True).status_code == 404
    address = f"/django-admin/{model}/add/"
    answer = admin_client.post(address, form("page.html"), follow=True)

    assert answer.status_code == 404
    assert not Document.objects.exists()


def test_no_model_of_the_django_admin_has_a_file():
    """A new one would be another road around the rules of the panel."""
    with_a_file = {
        model._meta.label
        for model in admin.site._registry
        for field in model._meta.fields
        if isinstance(field, FileField)
    }

    assert with_a_file == set()
