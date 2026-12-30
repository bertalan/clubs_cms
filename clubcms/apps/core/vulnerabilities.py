"""
Known vulnerabilities of the installed libraries.

Once a week the site asks OSV (https://osv.dev), a public database, and sends it only
the names and the versions of its libraries. A new finding goes to the administrators
by email, once, and stays on the home page of the admin until it is solved.

Without an answer nothing changes: the site never says that all is well.
"""

import logging
import re
from dataclasses import dataclass, field
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path
from time import monotonic
from urllib.parse import urlsplit

import httpx
from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.mail import send_mail
from django.db import models
from django.urls import reverse
from django.utils import timezone
from django.utils.translation import gettext as _
from django.utils.translation import override

logger = logging.getLogger(__name__)

SERVICE = "https://api.osv.dev/v1"
TIMEOUT = 5
# The worker stops a job after 60 seconds.
SECONDS_FOR_THE_RECORDS = 30


class LibraryVulnerability(models.Model):
    """A known vulnerability of an installed library, as found by the last check."""

    package = models.CharField(max_length=100, editable=False)
    version = models.CharField(max_length=50, editable=False)
    # Every name of the same vulnerability: CVE, GHSA, PYSEC.
    names = models.JSONField(default=list, editable=False)
    # The first is the one of the public page.
    record = models.CharField(max_length=100, editable=False)
    summary = models.CharField(max_length=250, blank=True, editable=False)
    fixed_in = models.CharField(max_length=250, blank=True, editable=False)
    emailed_at = models.DateTimeField(null=True, blank=True, editable=False)

    class Meta:
        ordering = ["package", "pk"]

    def __str__(self):
        return f"{self.package} {self.version}: {self.name}"

    @property
    def name(self):
        """The CVE if there is one, because everybody uses it."""
        return min(self.names, key=lambda name: (not name.startswith("CVE-"), name))

    @property
    def url(self):
        return f"https://osv.dev/vulnerability/{self.record}"


@dataclass
class Finding:
    package: str
    version: str
    record: str
    names: set[str]
    summary: str = ""
    fixed_in: list[str] = field(default_factory=list)


class NoAnswer(Exception):
    """The service gave no answer, or one that cannot be used."""


# -- This server --------------------------------------------------------------------


def _normal(name):
    """The form of a name that PyPI and OSV use."""
    return re.sub(r"[-_.]+", "-", name.strip()).lower()


def installed_libraries() -> dict[str, str]:
    """
    {name: installed version} of the libraries in requirements.lock.

    Only those: another package can be private, and its name would leave the site.
    """
    libraries = {}
    for line in (Path(settings.BASE_DIR) / "requirements.lock").read_text().splitlines():
        name, separator, _version = line.partition("==")
        if separator and not line.startswith("#"):
            name = _normal(name)
            try:
                libraries[name] = version(name)
            except PackageNotFoundError:
                continue
    return libraries


def accepted() -> dict[str, str]:
    """{name: reason} of the vulnerabilities that do not count. ci.sh reads the same file."""
    path = Path(settings.BASE_DIR) / "vulnerability-exceptions.txt"
    if not path.exists():
        return {}
    lines = [line.strip() for line in path.read_text().splitlines()]
    pairs = [line.partition(" ") for line in lines if line and not line.startswith("#")]
    return {name: reason.strip() for name, _space, reason in pairs}


def open_vulnerabilities() -> list[LibraryVulnerability]:
    """The findings that still hold: an update or an exception removes them at once."""
    found = list(LibraryVulnerability.objects.all())
    if not found:
        return []
    try:
        installed = installed_libraries()
    except FileNotFoundError:
        # An incomplete copy of the site. Nobody knows, so the notice stays.
        installed = {item.package: item.version for item in found}
    exceptions = accepted()
    return [
        item
        for item in found
        if installed.get(item.package) == item.version and exceptions.keys().isdisjoint(item.names)
    ]


# -- The weekly check -----------------------------------------------------------------


def check_libraries():
    if not settings.VULNERABILITY_CHECK:
        return
    try:
        libraries = installed_libraries()
    except FileNotFoundError as error:
        logger.error("The libraries cannot be checked: %s is missing.", error.filename)
        return
    try:
        findings, complete = _ask(libraries)
    except NoAnswer as error:
        logger.warning(
            "The check of the libraries got no answer (%s): it runs again in a week.", error
        )
        return
    exceptions = accepted()
    _store([f for f in findings if exceptions.keys().isdisjoint(f.names)], complete)
    _tell_the_administrators()


def _store(findings, complete):
    left = list(LibraryVulnerability.objects.all())
    for finding in findings:
        same = [
            item
            for item in left
            if item.package == finding.package and not finding.names.isdisjoint(item.names)
        ]
        item = same[0] if same else LibraryVulnerability(package=finding.package)
        item.version = finding.version
        item.names = sorted(finding.names | set(item.names))
        item.record = finding.record
        item.summary = finding.summary[:250]
        item.fixed_in = ", ".join(finding.fixed_in)[:250]
        item.save()
        left = [other for other in left if other not in same]
        for double in same[1:]:
            double.delete()
    if complete:
        for item in left:
            item.delete()


def _tell_the_administrators():
    """One email to each administrator with what nobody has been told yet."""
    new = list(LibraryVulnerability.objects.filter(emailed_at=None))
    people = [
        user
        for user in get_user_model().objects.filter(is_active=True, is_superuser=True)
        if user.email
    ]
    if not new or not people:
        return
    sent = False
    for user in people:
        # Imported here: that module imports the pages, which import this one.
        from apps.notifications.services import get_email_language

        with override(get_email_language(user)):
            subject, text = _email(new)
        try:
            send_mail(subject, text, settings.DEFAULT_FROM_EMAIL, [user.email])
            sent = True
        except Exception as error:
            # Without the text: a mail server can repeat the address in it.
            logger.error(
                "An email about the libraries was not sent to user %s: %s",
                user.pk,
                type(error).__name__,
            )
    if sent:
        LibraryVulnerability.objects.filter(pk__in=[item.pk for item in new]).update(
            emailed_at=timezone.now()
        )


def _email(found):
    site = settings.WAGTAILADMIN_BASE_URL.rstrip("/")
    parts = [_("The weekly check found known vulnerabilities in the libraries that the site uses.")]
    for item in found:
        fixed = (
            _("Fixed in: %(versions)s") % {"versions": item.fixed_in}
            if item.fixed_in
            else _("No fixed version yet.")
        )
        title = f"{item} ({item.summary})" if item.summary else str(item)
        parts.append(f"{title}\n{fixed}\n{item.url}")
    parts.append(_("Update the site, or ask the person who runs the server."))
    parts.append(
        _(
            "You get one email for each vulnerability. The home page of the admin shows "
            "those that are still open:"
        )
        + f"\n{site}{reverse('wagtailadmin_home')}"
    )
    subject = _("Known vulnerabilities in the libraries of the site")
    return f"[{urlsplit(site).hostname}] {subject}", "\n\n".join(parts)


# -- The service ------------------------------------------------------------------------


def _ask(libraries):
    """
    The vulnerabilities of these libraries, and whether every record arrived.

    https://google.github.io/osv.dev/post-v1-querybatch/ gives only the names of the
    records: each one is then read by itself.
    """
    with httpx.Client(timeout=TIMEOUT) as client:
        names = _names_of_the_records(client, libraries)
        findings, complete = [], True
        deadline = monotonic() + SECONDS_FOR_THE_RECORDS
        for package, record in names:
            if any(package == old.package and record in old.names for old in findings):
                continue  # another name of a record that is already here
            if monotonic() > deadline:
                logger.warning("The check of the libraries was too slow and stopped early.")
                return findings, False
            try:
                answer = _json(client.get, f"{SERVICE}/vulns/{record}")
                finding = _finding(answer, package, libraries[package])
            except NoAnswer as error:
                logger.warning("No details of %s (%s): asked again in a week.", record, error)
                complete = False
                continue
            if finding:
                _merge(findings, finding)
    return findings, complete


def _names_of_the_records(client, libraries):
    """[(package, name of the record)]. A long answer comes in pages."""
    queries = [
        {"package": {"name": name, "ecosystem": "PyPI"}, "version": number}
        for name, number in libraries.items()
    ]
    found = []
    while queries:
        answer = _json(client.post, f"{SERVICE}/querybatch", json={"queries": queries})
        try:
            results = answer["results"]
            if len(results) != len(queries):
                raise ValueError
            next_page = []
            for query, result in zip(queries, results):
                for item in result.get("vulns", []):
                    found.append((query["package"]["name"], str(item["id"])))
                if token := result.get("next_page_token"):
                    next_page.append(query | {"page_token": token})
        except (KeyError, TypeError, ValueError, AttributeError) as error:
            raise NoAnswer("OSV gave no valid answer") from error
        queries = next_page
    return found


def _json(method, *args, **kwargs):
    try:
        response = method(*args, **kwargs)
        response.raise_for_status()
        return response.json()
    except httpx.HTTPStatusError as error:
        raise NoAnswer(f"OSV gave no valid answer: HTTP {error.response.status_code}") from error
    except httpx.HTTPError as error:
        raise NoAnswer(f"OSV did not answer: {type(error).__name__}") from error
    except ValueError as error:
        raise NoAnswer("OSV gave no valid answer") from error


def _finding(record, package, installed):
    """What a record says of this package, or None if it was withdrawn."""
    try:
        if record.get("withdrawn"):
            return None
        fixed = [
            event["fixed"]
            for affected in record.get("affected", [])
            if affected.get("package", {}).get("ecosystem") == "PyPI"
            and _normal(affected["package"].get("name", "")) == package
            for affected_range in affected.get("ranges", [])
            if affected_range.get("type") == "ECOSYSTEM"
            for event in affected_range.get("events", [])
            if "fixed" in event
        ]
        return Finding(
            package=package,
            version=installed,
            record=record["id"],
            names={record["id"], *record.get("aliases", [])},
            summary=" ".join(str(record.get("summary") or "").split()),
            fixed_in=list(dict.fromkeys(fixed)),
        )
    except (KeyError, TypeError, AttributeError) as error:
        raise NoAnswer("OSV gave no valid answer") from error


def _merge(findings, new):
    """Two databases often describe the same vulnerability, each with its own name."""
    for old in [
        old
        for old in findings
        if old.package == new.package and not old.names.isdisjoint(new.names)
    ]:
        findings.remove(old)
        new.names |= old.names
        new.record = old.record
        new.summary = old.summary or new.summary
        new.fixed_in = old.fixed_in or new.fixed_in
    findings.append(new)
