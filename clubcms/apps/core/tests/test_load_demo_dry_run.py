"""``load_demo --flush`` deletes the site: without --apply it only says so."""

import re
import sqlite3
from contextlib import closing
from io import StringIO
from pathlib import Path
from unittest.mock import patch

import pytest
from django.apps import apps
from django.conf import settings
from django.core.management import call_command
from django.db import connection
from django.test.utils import CaptureQueriesContext
from wagtail.models import Page

from apps.core.demo.loader import DemoLoader
from apps.events.models import EventRegistration
from apps.factories import ClubUserFactory, ExternalEventFactory
from apps.website.models import FAQ, EventDetailPage, HomePage, SiteSettings


def load_demo(*args):
    out = StringIO()
    with patch.object(DemoLoader, "_download_images", return_value={}):
        call_command("load_demo", "--lang", "en", *args, stdout=out)
    return out.getvalue()


def rows():
    """The number of rows of every table."""
    return {model._meta.label: model._base_manager.count() for model in apps.get_models()}


@pytest.fixture()
def demo_file(db):
    call_command("build_demo_db", lang="en", verbosity=0)


@pytest.fixture()
def site(demo_file):
    """A site with content of its own beside the demo."""
    load_demo("--primary")
    FAQ.objects.create(question="Old question", answer="Old answer")
    ExternalEventFactory()
    EventRegistration.objects.create(
        user=ClubUserFactory(), event=EventDetailPage.objects.first()
    )


def test_flush_without_apply_only_reads(site):
    before = rows()

    with CaptureQueriesContext(connection) as queries:
        output = load_demo("--primary", "--flush")

    assert [q["sql"] for q in queries if not q["sql"].startswith("SELECT")] == []
    assert rows() == before
    assert "Nothing was changed" in output
    assert "--apply" in output


def test_the_list_has_the_rows_that_the_flush_deletes(site):
    output = load_demo("--flush")
    before = rows()

    path = Path(settings.BASE_DIR) / "fixtures" / "demo" / "demo_en.sqlite3"
    loader = DemoLoader(path, StringIO(), None)
    with closing(sqlite3.connect(path)) as loader.conn:
        loader.conn.row_factory = sqlite3.Row
        loader._flush()

    after = rows()
    listed = {name: int(count) for count, name in re.findall(r"^ +(\d+)  (\w+\.\w+)$", output, re.M)}
    # Page and Site too: the site goes with its home page.
    names = {"wagtailcore.Page", "wagtailcore.Site"} | {
        model._meta.label for model in apps.get_models() if model.__module__.startswith("apps.")
    }
    deleted = {name: before[name] - after[name] for name in names if before[name] != after[name]}
    assert {name: listed.get(name) for name in deleted} == deleted
    assert names & set(listed) == set(deleted)
    assert deleted["wagtailcore.Site"] == 1
    assert deleted["website.FAQ"] == 5  # 4 of the demo
    assert deleted["federation.ExternalEvent"] >= 1  # through its club


def test_the_list_says_what_would_be_loaded(demo_file):
    output = load_demo("--primary", "--flush")

    _, loaded = output.split("would load")
    assert re.search(r"^ +[1-9]\d*  pages$", loaded, re.M)
    assert re.search(r"^ +4  faqs$", loaded, re.M)
    assert not HomePage.objects.exists()


def test_primary_also_lists_the_first_page_of_wagtail(demo_file):
    first = Page.objects.get(depth=2)
    assert first.slug == "home"

    assert "wagtailcore.Page" not in load_demo("--flush")
    assert re.search(r"^ +1  wagtailcore\.Page$", load_demo("--primary", "--flush"), re.M)


def test_flush_with_apply_replaces_the_content(site):
    load_demo("--primary", "--flush", "--apply")

    assert not FAQ.objects.filter(question="Old question").exists()
    assert FAQ.objects.exists()
    assert HomePage.objects.count() == 1
    assert SiteSettings.objects.count() == 1


def test_without_flush_it_loads_at_once(demo_file):
    load_demo("--primary")

    assert HomePage.objects.exists()
