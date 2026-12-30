"""The weekly check of the installed libraries, with a fake database of vulnerabilities."""

import json
import re
import subprocess
from importlib.metadata import version
from pathlib import Path

import httpx
import pytest
from django.conf import settings as django_settings
from django.contrib.auth.models import Permission
from django.core.management import call_command
from django.urls import reverse
from django_q.models import Schedule

from apps.core import vulnerabilities
from apps.core.mail import SuperuserEmail
from apps.core.models import LibraryVulnerability
from apps.core.schedules import JOBS, sync_schedules
from apps.factories import ClubUserFactory

BASE = Path(django_settings.BASE_DIR)
LIBRARIES = {"django": "6.1.4", "pillow": "13.0.0", "requests": "2.34.2"}


def record(name, *aliases, package="django", fixed=("6.1.5",), summary="A problem", **more):
    events = [{"introduced": "0"}, *({"fixed": number} for number in fixed)]
    return {
        "id": name,
        "aliases": list(aliases),
        "summary": summary,
        "affected": [
            {
                "package": {"ecosystem": "PyPI", "name": package},
                "ranges": [{"type": "ECOSYSTEM", "events": events}],
            },
            {
                "package": {"ecosystem": "npm", "name": package},
                "ranges": [{"type": "SEMVER", "events": [{"fixed": "99.0"}]}],
            },
        ],
        **more,
    }


class FakeDatabase:
    """Answers like api.osv.dev. ``found`` says which records each library has."""

    def __init__(self):
        self.requests = []
        self.records = {}
        self.found = {}
        self.status = {}  # path: HTTP status
        self.batch = None  # an answer in place of the right one

    def add(self, *records, package="django"):
        for item in records:
            self.records[item["id"]] = item
            self.found.setdefault(package, []).append(item["id"])

    def __call__(self, request):
        self.requests.append(request)
        path = request.url.path
        if path in self.status:
            return httpx.Response(self.status[path], text="busy")
        if path == "/v1/querybatch":
            if self.batch is not None:
                return httpx.Response(200, **self.batch)
            asked = json.loads(request.content)["queries"]
            return httpx.Response(200, json={"results": [self._result(query) for query in asked]})
        return httpx.Response(200, json=self.records[path.rpartition("/")[2]])

    def _result(self, query):
        names = self.found.get(query["package"]["name"], [])
        return {"vulns": [{"id": name, "modified": "2026-12-01T00:00:00Z"} for name in names]}


@pytest.fixture()
def database(monkeypatch):
    fake = FakeDatabase()
    client = httpx.Client
    monkeypatch.setattr(
        vulnerabilities.httpx,
        "Client",
        lambda **options: client(transport=httpx.MockTransport(fake), **options),
    )
    monkeypatch.setattr(vulnerabilities, "installed_libraries", lambda: dict(LIBRARIES))
    return fake


@pytest.fixture()
def admins(db):
    first = ClubUserFactory(is_superuser=True, is_staff=True, email="one@club.example")
    second = ClubUserFactory(is_superuser=True, is_staff=True, email="two@club.example")
    ClubUserFactory(is_superuser=True, is_staff=True, email="")
    ClubUserFactory(is_superuser=True, is_staff=True, email="gone@club.example", is_active=False)
    ClubUserFactory(is_staff=True, email="staff@club.example")
    return first, second


def check():
    vulnerabilities.check_libraries()


def stored():
    return {
        (item.package, item.version, item.name)
        for item in LibraryVulnerability.objects.all()
    }


# -- What leaves the site ---------------------------------------------------------


def test_only_names_and_versions_leave_the_site(database, admins, settings):
    settings.ALLOWED_HOSTS = ["club.example"]
    settings.WAGTAILADMIN_BASE_URL = "https://club.example"
    database.add(record("GHSA-1", "CVE-1"))

    check()

    first, second = database.requests
    assert str(first.url) == "https://api.osv.dev/v1/querybatch"
    assert json.loads(first.content) == {
        "queries": [
            {"package": {"name": name, "ecosystem": "PyPI"}, "version": number}
            for name, number in LIBRARIES.items()
        ]
    }
    assert str(second.url) == "https://api.osv.dev/v1/vulns/GHSA-1"
    assert second.content == b""
    for request in database.requests:
        assert set(request.headers) <= {
            "host", "accept", "accept-encoding", "connection", "user-agent",
            "content-length", "content-type",
        }
        assert request.headers["user-agent"].startswith("python-httpx/")
        assert "club" not in str(request.headers) + request.content.decode()


def test_the_libraries_are_those_of_the_lock_file_with_the_installed_version():
    libraries = vulnerabilities.installed_libraries()

    assert libraries["django"] == version("django")
    assert libraries["django-allauth"] == version("django-allauth")
    # Others can be private, and their name would say something about the site.
    assert "pytest" not in libraries
    assert all(re.fullmatch(r"[a-z0-9-]+", name) for name in libraries)


def test_a_library_that_is_not_installed_is_not_asked(tmp_path, settings):
    settings.BASE_DIR = tmp_path
    (tmp_path / "requirements.lock").write_text("# note\nDjango==1.0\nno_such_library==3\n")

    assert vulnerabilities.installed_libraries() == {"django": version("django")}


# -- One notice for each vulnerability ----------------------------------------------


def test_the_administrators_get_one_email_for_each_vulnerability(database, admins, mailoutbox):
    database.add(record("GHSA-1", "CVE-2026-1", summary="Slow\r\nregular expression"))

    check()
    check()

    assert [message.to for message in mailoutbox] == [["one@club.example"], ["two@club.example"]]
    text = mailoutbox[0].body
    assert "django 6.1.4: CVE-2026-1 (Slow regular expression)" in text
    assert "Fixed in: 6.1.5" in text
    assert "99.0" not in text
    assert "https://osv.dev/vulnerability/GHSA-1" in text
    assert stored() == {("django", "6.1.4", "CVE-2026-1")}


def test_a_new_vulnerability_does_not_repeat_the_old_one(database, admins, mailoutbox):
    database.add(record("GHSA-1", "CVE-2026-1"))
    check()
    mailoutbox.clear()

    database.add(record("GHSA-2", "CVE-2026-2", package="pillow", fixed=()), package="pillow")
    check()

    assert len(mailoutbox) == 2
    assert "CVE-2026-2" in mailoutbox[0].body
    assert "No fixed version yet" in mailoutbox[0].body
    assert "CVE-2026-1" not in mailoutbox[0].body


def test_two_records_of_the_same_vulnerability_count_once(database, admins, mailoutbox):
    database.add(
        record("PYSEC-1", "CVE-2026-1", summary=""),
        record("GHSA-1", "CVE-2026-1", "PYSEC-1"),
    )

    check()

    assert LibraryVulnerability.objects.count() == 1
    assert mailoutbox[0].body.count("CVE-2026-1") == 1
    assert "A problem" in mailoutbox[0].body


def test_a_vulnerability_that_gets_its_cve_later_is_the_same(database, admins, mailoutbox):
    database.add(record("GHSA-1"))
    check()
    database.records["GHSA-1"]["aliases"] = ["CVE-2026-1"]
    database.add(record("PYSEC-1", "CVE-2026-1"))

    check()

    assert len(mailoutbox) == 2  # one for each administrator
    assert stored() == {("django", "6.1.4", "CVE-2026-1")}


def test_an_update_that_does_not_solve_it_sends_nothing_new(
    database, admins, mailoutbox, monkeypatch
):
    database.add(record("GHSA-1", "CVE-2026-1"))
    check()
    monkeypatch.setattr(
        vulnerabilities, "installed_libraries", lambda: LIBRARIES | {"django": "6.1.5"}
    )

    check()

    assert len(mailoutbox) == 2
    assert stored() == {("django", "6.1.5", "CVE-2026-1")}


def test_the_email_is_in_the_language_of_the_person(database, admins, mailoutbox, add_translations):
    from wagtail.users.models import UserProfile

    add_translations("it", {"Known vulnerabilities in the libraries of the site": "Falle note"})
    UserProfile.objects.create(user=admins[1], preferred_language="it")
    database.add(record("GHSA-1", "CVE-2026-1"))

    check()

    assert [message.subject.endswith("Falle note") for message in mailoutbox] == [False, True]


def test_an_email_that_does_not_leave_is_sent_the_week_after(
    database, admins, mailoutbox, monkeypatch, caplog
):
    database.add(record("GHSA-1", "CVE-2026-1"))

    def refuse(message):
        raise OSError("secret-host refused")

    with monkeypatch.context() as patch:
        patch.setattr(SuperuserEmail, "send", refuse)
        check()
    assert stored()  # the notice in the admin is there
    assert "OSError" in caplog.text
    assert "secret-host" not in caplog.text

    check()

    assert len(mailoutbox) == 2


# -- Exceptions ---------------------------------------------------------------------


def test_an_accepted_vulnerability_is_not_reported(database, admins, mailoutbox):
    accepted = next(iter(vulnerabilities.accepted()))
    database.add(
        record("GHSA-1", accepted, package="pillow", fixed=()),
        record("PYSEC-1", "GHSA-1", package="pillow", fixed=()),
        package="pillow",
    )

    check()

    assert not LibraryVulnerability.objects.exists()
    assert mailoutbox == []


def test_every_exception_has_a_reason():
    exceptions = vulnerabilities.accepted()

    assert exceptions
    for name, reason in exceptions.items():
        assert re.fullmatch(r"(CVE|GHSA|PYSEC)-[\w-]+", name)
        assert len(reason) > 20


def test_the_ci_reads_the_same_exceptions():
    script = (BASE / "scripts/ci.sh").read_text()
    assert "vulnerability-exceptions.txt" in script
    assert not re.search(r"--ignore-vuln[ =](CVE|GHSA|PYSEC)", script)

    step = re.search(r"^IGNORED=\(\)\n.*?^done.*?$", script, re.S | re.M).group()
    printed = subprocess.run(
        ["bash", "-euc", f'APP_DIR="{BASE}"\n{step}\necho "${{IGNORED[@]}}"'],
        capture_output=True,
        text=True,
        check=True,
    ).stdout.split()
    assert printed == [
        word for name in vulnerabilities.accepted() for word in ("--ignore-vuln", name)
    ]


# -- No answer ----------------------------------------------------------------------


@pytest.mark.parametrize(
    "answer",
    [
        {"status": 500},
        {"status": 429},
        {"json": {"results": []}},
        {"json": []},
        {"text": "<h1>Welcome</h1>"},
    ],
)
def test_without_an_answer_nothing_changes(database, admins, mailoutbox, caplog, answer):
    database.add(record("GHSA-1", "CVE-2026-1"))
    check()
    mailoutbox.clear()
    if "status" in answer:
        database.status["/v1/querybatch"] = answer["status"]
    else:
        database.batch = answer

    check()

    assert stored() == {("django", "6.1.4", "CVE-2026-1")}
    assert mailoutbox == []
    assert "gave no valid answer" in caplog.text


def test_a_silent_service_does_not_stop_the_worker(monkeypatch, admins, caplog):
    def silent(request):
        raise httpx.ConnectTimeout("slow")

    client = httpx.Client
    monkeypatch.setattr(
        vulnerabilities.httpx,
        "Client",
        lambda **options: client(transport=httpx.MockTransport(silent), **options),
    )

    check()

    assert "ConnectTimeout" in caplog.text


def test_one_record_without_an_answer_does_not_hide_the_others(
    database, admins, mailoutbox, caplog
):
    database.add(record("GHSA-1", "CVE-2026-1"))
    check()
    mailoutbox.clear()
    database.add(record("GHSA-2", "CVE-2026-2"))
    database.status["/v1/vulns/GHSA-1"] = 500

    check()

    assert {name for _, _, name in stored()} == {"CVE-2026-1", "CVE-2026-2"}
    assert "CVE-2026-2" in mailoutbox[0].body
    assert "GHSA-1" in caplog.text


def test_a_slow_service_keeps_what_was_known(database, admins, monkeypatch, caplog):
    database.add(record("GHSA-1", "CVE-2026-1"))
    check()
    monkeypatch.setattr(vulnerabilities, "SECONDS_FOR_THE_RECORDS", -1)
    database.add(record("GHSA-2", "CVE-2026-2"))

    check()

    assert {name for _, _, name in stored()} == {"CVE-2026-1"}
    assert caplog.text.count("too slow") == 1


def test_a_record_with_a_known_name_is_not_asked(database, admins):
    """A site that is years behind has hundreds of them, each with two names."""
    database.add(record("GHSA-1", "CVE-2026-1", "PYSEC-1"), record("PYSEC-1", "CVE-2026-1"))

    check()

    assert [request.url.path for request in database.requests] == [
        "/v1/querybatch",
        "/v1/vulns/GHSA-1",
    ]


def test_a_long_answer_comes_in_pages(database, admins):
    first, second = record("GHSA-1", "CVE-2026-1"), record("GHSA-2", "CVE-2026-2")
    database.add(first, second)
    asked = []

    def pages(query):
        asked.append(query)
        if query["package"]["name"] != "django":
            return {}
        if "page_token" in query:
            return {"vulns": [{"id": "GHSA-2"}]}
        return {"vulns": [{"id": "GHSA-1"}], "next_page_token": "more"}

    database._result = pages

    check()

    assert {name for _, _, name in stored()} == {"CVE-2026-1", "CVE-2026-2"}
    assert [query.get("page_token") for query in asked] == [None, None, None, "more"]


# -- The end of a vulnerability -------------------------------------------------------


def test_a_solved_vulnerability_leaves_the_list(database, admins):
    database.add(record("GHSA-1", "CVE-2026-1"))
    check()
    database.found.clear()

    check()

    assert not LibraryVulnerability.objects.exists()


def test_a_withdrawn_vulnerability_does_not_count(database, admins, mailoutbox):
    database.add(record("GHSA-1", "CVE-2026-1", withdrawn="2026-12-20T00:00:00Z"))

    check()

    assert not LibraryVulnerability.objects.exists()
    assert mailoutbox == []


# -- The notice in the admin ------------------------------------------------------------


def home_page(client, user):
    client.force_login(user)
    return client.get(reverse("wagtailadmin_home")).content.decode()


def test_the_admin_shows_the_notice_until_the_update(database, admins, client, monkeypatch):
    database.add(record("GHSA-1", "CVE-2026-1", summary="<b>Bold</b> problem"))
    check()

    page = home_page(client, admins[0])
    assert "CVE-2026-1" in page
    assert "django 6.1.4" in page
    assert "&lt;b&gt;Bold&lt;/b&gt; problem" in page

    # The update is there, and the next check is in some days.
    monkeypatch.setattr(
        vulnerabilities, "installed_libraries", lambda: LIBRARIES | {"django": "6.1.5"}
    )
    assert "CVE-2026-1" not in home_page(client, admins[0])


def test_a_new_exception_removes_the_notice_at_once(database, admins, client, monkeypatch):
    database.add(record("GHSA-1", "CVE-2026-1"))
    check()
    monkeypatch.setattr(vulnerabilities, "accepted", lambda: {"CVE-2026-1": "why"})

    assert "CVE-2026-1" not in home_page(client, admins[0])


def test_only_administrators_see_the_notice(database, admins, client):
    database.add(record("GHSA-1", "CVE-2026-1"))
    check()
    editor = ClubUserFactory()
    editor.user_permissions.add(Permission.objects.get(codename="access_admin"))

    assert "CVE-2026-1" not in home_page(client, editor)


def test_no_notice_ever_says_that_all_is_well(admins, client):
    assert "vulnerabilit" not in home_page(client, admins[0]).lower()


# -- The setting --------------------------------------------------------------------------


@pytest.mark.django_db
def test_the_check_runs_every_week_unless_it_is_off(settings):
    job = JOBS["library-vulnerabilities"]
    assert job.weekday is not None

    settings.VULNERABILITY_CHECK = True
    sync_schedules()
    assert Schedule.objects.filter(func=job.func, schedule_type="W").count() == 1

    settings.VULNERABILITY_CHECK = False
    call_command("migrate", verbosity=0)
    assert not Schedule.objects.filter(func=job.func).exists()


def test_the_job_does_nothing_when_the_setting_is_off(database, admins, settings):
    """Between the change of the setting and the next migrate."""
    settings.VULNERABILITY_CHECK = False

    check()

    assert database.requests == []


# -- An incomplete copy of the site -------------------------------------------------------


def test_without_the_lock_file_the_admin_works_and_the_notice_stays(
    admins, client, settings, tmp_path, caplog, mailoutbox
):
    LibraryVulnerability.objects.create(
        package="django", version="6.1.4", names=["CVE-2026-1"], record="GHSA-1"
    )
    settings.BASE_DIR = tmp_path

    assert "CVE-2026-1" in home_page(client, admins[0])
    check()

    assert "requirements.lock" in caplog.text
    assert LibraryVulnerability.objects.exists()
    assert mailoutbox == []
