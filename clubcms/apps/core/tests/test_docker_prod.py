"""
T09 — Test configurazione Docker produzione.

Verifica che i file di deploy esistano e siano correttamente configurati.
"""

import gettext
import gzip
import os
import re
import shutil
import stat
import subprocess
import textwrap
import urllib.request
from ipaddress import ip_address, ip_network
from pathlib import Path

import pytest
from django.conf import settings
from django.test import TestCase

from apps.core.http import get_client_ip


class TestDockerProdFiles(TestCase):
    """Verify production deployment files exist and are correct."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        # In Docker: BASE_DIR=/app (files mounted here).
        # Locally: BASE_DIR=.../clubcms, files also inside clubcms/.
        cls.base = Path(settings.BASE_DIR)

    def test_docker_compose_prod_exists(self):
        path = self.base / "docker-compose.prod.yml"
        self.assertTrue(path.exists(), "docker-compose.prod.yml missing")

    def test_docker_compose_prod_has_gunicorn(self):
        content = (self.base / "docker-compose.prod.yml").read_text()
        self.assertIn("gunicorn", content)

    def test_docker_compose_prod_has_healthcheck(self):
        content = (self.base / "docker-compose.prod.yml").read_text()
        self.assertIn("healthcheck", content)
        self.assertIn("/health/", content)

    def test_docker_compose_prod_has_qcluster(self):
        content = (self.base / "docker-compose.prod.yml").read_text()
        self.assertIn("qcluster", content)
        self.assertIn("manage.py qcluster", content)

    def test_docker_compose_prod_uses_prod_settings(self):
        content = (self.base / "docker-compose.prod.yml").read_text()
        self.assertIn("clubcms.settings.prod", content)

    def test_docker_compose_prod_has_env_file(self):
        content = (self.base / "docker-compose.prod.yml").read_text()
        self.assertIn("env_file", content)

    def test_docker_compose_prod_restart_policy(self):
        content = (self.base / "docker-compose.prod.yml").read_text()
        self.assertIn("unless-stopped", content)

    def test_nginx_conf_exists(self):
        path = self.base / "deploy" / "nginx.conf"
        self.assertTrue(path.exists(), "deploy/nginx.conf missing")

    def test_nginx_has_ssl(self):
        content = (self.base / "deploy" / "nginx.conf").read_text()
        self.assertIn("ssl_certificate", content)
        self.assertIn("443", content)

    def test_nginx_has_static_media(self):
        content = (self.base / "deploy" / "nginx.conf").read_text()
        self.assertIn("/static/", content)
        self.assertIn("/media/", content)

    def test_nginx_has_security_headers(self):
        content = (self.base / "deploy" / "nginx.conf").read_text()
        self.assertIn("X-Frame-Options", content)
        self.assertIn("X-Content-Type-Options", content)
        self.assertIn("Strict-Transport-Security", content)

    def test_nginx_proxies_to_django(self):
        content = (self.base / "deploy" / "nginx.conf").read_text()
        self.assertIn("proxy_pass", content)
        self.assertIn("X-Forwarded-For", content)

    def test_deploy_script_exists(self):
        path = self.base / "deploy" / "deploy.sh"
        self.assertTrue(path.exists(), "deploy/deploy.sh missing")

    def test_deploy_script_executable(self):
        import os
        path = self.base / "deploy" / "deploy.sh"
        self.assertTrue(os.access(path, os.X_OK), "deploy.sh not executable")

    def test_deploy_script_has_backup(self):
        content = (self.base / "deploy" / "deploy.sh").read_text()
        self.assertIn("backup.sh", content)

    def test_deploy_script_has_migrate(self):
        content = (self.base / "deploy" / "deploy.sh").read_text()
        self.assertIn("migrate", content)

    def test_deploy_script_has_collectstatic(self):
        content = (self.base / "deploy" / "deploy.sh").read_text()
        self.assertIn("collectstatic", content)

    def test_deploy_script_has_health_check(self):
        content = (self.base / "deploy" / "deploy.sh").read_text()
        self.assertIn("health", content.lower())

    def test_backup_script_exists(self):
        path = self.base / "deploy" / "backup.sh"
        self.assertTrue(path.exists(), "deploy/backup.sh missing")

    def test_env_prod_example_exists(self):
        path = self.base / ".env.prod.example"
        self.assertTrue(path.exists(), ".env.prod.example missing")

    def test_env_prod_has_required_vars(self):
        content = (self.base / ".env.prod.example").read_text()
        for var in ["SECRET_KEY", "POSTGRES_PASSWORD", "DATABASE_URL",
                     "ALLOWED_HOSTS", "EMAIL_HOST", "DOMAIN"]:
            self.assertIn(var, content, f"{var} missing from .env.prod.example")


def test_docker_compose_prod_mounts_private_media_in_the_app_only():
    content = (Path(settings.BASE_DIR) / "docker-compose.prod.yml").read_text()
    services, volumes = content.split("\nvolumes:\n")
    blocks = dict(re.findall(r"^  (\w+):\n((?:    .*\n|\n)+)", services + "\n", re.M))

    mount = "- private_media_data:/app/private_media\n"
    assert mount in blocks["web"]
    assert mount in blocks["qcluster"]
    assert "private_media" not in blocks["nginx"]
    assert "  private_media_data:\n" in volumes


def test_docker_compose_prod_trusts_only_the_address_of_its_nginx(settings, rf):
    content = (Path(settings.BASE_DIR) / "docker-compose.prod.yml").read_text()
    services, networks = content.split("\nnetworks:\n")
    blocks = dict(re.findall(r"^  (\w+):\n((?:    .*\n|\n)+)", services + "\n", re.M))

    trusted = re.search(r"- TRUSTED_PROXY_IPS=(.+)\n", blocks["web"]).group(1)
    nginx = re.search(r"ipv4_address: (.+)\n", blocks["nginx"]).group(1)
    assert trusted == nginx

    # No other container, nor the host, can be given that address.
    subnet, ip_range, gateway = (
        re.search(rf"{key}: (.+)\n", networks).group(1)
        for key in ("subnet", "ip_range", "gateway")
    )
    assert ip_address(nginx) in ip_network(subnet)
    assert ip_address(nginx) not in ip_network(ip_range)
    assert nginx != gateway

    settings.TRUSTED_PROXY_IPS = [trusted]
    request = rf.get("/", REMOTE_ADDR=nginx, HTTP_X_REAL_IP="203.0.113.9")
    assert get_client_ip(request) == "203.0.113.9"


def _prod_services():
    """The lines of each service in docker-compose.prod.yml, by name."""
    content = (Path(settings.BASE_DIR) / "docker-compose.prod.yml").read_text()
    services = content.split("\nvolumes:\n")[0]
    return dict(re.findall(r"^  (\w+):\n((?:    .*\n|\n)+)", services + "\n", re.M))


@pytest.mark.parametrize("hosts", ["club.org,www.club.org", " .club.org", "*"])
def test_the_health_check_gets_an_answer_in_production(
    client, db, settings, monkeypatch, hosts
):
    settings.ALLOWED_HOSTS = [host.strip() for host in hosts.split(",")]
    settings.SECURE_SSL_REDIRECT = True
    settings.SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")
    sent = []
    monkeypatch.setenv("ALLOWED_HOSTS", hosts)
    monkeypatch.setattr(urllib.request, "urlopen", lambda request, timeout: sent.append(request))

    program = re.search(
        r"test:\n +- CMD\n +- python\n +- -c\n +- \|\n((?: {10}.*\n)+)", _prod_services()["web"]
    ).group(1)
    exec(textwrap.dedent(program), {})

    (request,) = sent
    assert request.full_url == "http://localhost:8000/health/"
    assert client.get("/health/", headers=dict(request.headers)).status_code == 200
    # These settings refuse a request without the headers, as a real site does.
    assert client.get("/health/", headers={"Host": "localhost"}).status_code in (301, 400)


@pytest.mark.parametrize("name", ["nginx.conf", "clubs.betabi.it/nginx.conf"])
def test_nginx_forwards_the_health_check_as_any_other_page(name):
    conf = (Path(settings.BASE_DIR) / "deploy" / name).read_text()
    location = re.search(r"location /health/ \{(.*?)\}", conf, re.S).group(1)

    assert "proxy_set_header Host $host;" in location
    assert "proxy_set_header X-Forwarded-Proto $scheme;" in location


def test_the_worker_runs_the_image_built_for_the_site():
    services = _prod_services()

    assert "    build:\n" in services["web"]
    assert "    image: clubcms-app\n" in services["web"]
    assert "    image: clubcms-app\n" in services["qcluster"]
    assert "build:" not in services["qcluster"]


def _run_entrypoint(tmp_path, failing="", command=("echo", "started"), database="exit 0"):
    """``database`` is what the stub does when the script tries to connect."""
    calls = tmp_path / "calls"
    stub = tmp_path / "python"
    stub.write_text(
        f'#!/bin/bash\necho "$*" >> "{calls}"\n'
        f'if [ "$1 $2" = "-m clubcms.database_check" ]; then {database}; fi\n'
        f'if [ "$2" = "{failing}" ]; then echo "{failing} is broken" >&2; exit 1; fi\n'
    )
    stub.chmod(0o755)
    (tmp_path / "sleep").write_text("#!/bin/bash\n")
    (tmp_path / "sleep").chmod(0o755)
    return subprocess.run(
        ["bash", str(Path(settings.BASE_DIR) / "entrypoint.sh"), *command],
        env={"PATH": f"{tmp_path}:{os.environ['PATH']}"},
        capture_output=True,
        text=True,
        timeout=60,
    )


def test_the_container_starts_after_making_the_cache_table(tmp_path):
    result = _run_entrypoint(tmp_path)

    assert result.returncode == 0
    assert result.stdout.endswith("started\n")
    assert "createcachetable" in (tmp_path / "calls").read_text()


def test_the_container_stops_when_the_cache_table_cannot_be_made(tmp_path):
    result = _run_entrypoint(tmp_path, failing="createcachetable")

    assert result.returncode != 0
    assert "started" not in result.stdout
    assert "createcachetable is broken" in result.stderr


SERVERS = [
    ["gunicorn", "clubcms.wsgi:application"],
    ["python", "manage.py", "qcluster"],
    ["python", "manage.py", "runserver", "0.0.0.0:8888"],
]


@pytest.mark.parametrize("command", SERVERS, ids=["site", "worker", "development"])
def test_the_container_stops_when_the_migrations_fail(tmp_path, command):
    result = _run_entrypoint(tmp_path, failing="migrate", command=command)

    assert result.returncode != 0
    assert "migrate is broken" in result.stderr
    assert "ERROR: migrate failed" in result.stderr
    assert "Starting application" not in result.stdout
    assert command[-1] not in (tmp_path / "calls").read_text()


def test_the_commands_of_the_compose_files_are_the_ones_that_stop():
    base = Path(settings.BASE_DIR)
    text = (base / "docker-compose.prod.yml").read_text()
    text += (base / "docker-compose.yml").read_text()
    starts = re.findall(r"^    command: (?:>-\n +)?(.*)$", text, re.M)
    starts = [line for line in starts if not line.startswith("postgres")]

    assert sorted(line.split()[:3] for line in starts) == sorted(line[:3] for line in SERVERS)


def test_a_command_that_can_repair_the_database_runs_also_when_the_migrations_fail(tmp_path):
    command = ["python", "manage.py", "backups", "restore", "latest"]
    result = _run_entrypoint(tmp_path, failing="migrate", command=command)

    assert result.returncode == 0
    assert "WARNING: migrate failed" in result.stderr
    assert "backups restore latest" in (tmp_path / "calls").read_text()


def test_the_wait_for_the_database_says_why_and_has_an_end(tmp_path):
    result = _run_entrypoint(tmp_path, database="echo wrong password >&2; exit 1")

    assert result.returncode != 0
    assert result.stdout.count("wrong password") == 1  # not a line for each try
    assert "ERROR: the database does not answer" in result.stderr
    assert "migrate" not in (tmp_path / "calls").read_text()


def test_a_wrong_setting_stops_the_start_at_once(tmp_path):
    result = _run_entrypoint(tmp_path, database="echo wrong minutes >&2; exit 2")

    assert result.returncode != 0
    assert "wrong minutes" in result.stdout
    assert "ERROR: a setting is wrong" in result.stderr
    assert "the database does not answer" not in result.stderr
    assert (tmp_path / "calls").read_text() == "-m clubcms.database_check\n"


def test_the_wait_for_the_database_goes_on_when_it_answers(tmp_path):
    late = f'if mkdir "{tmp_path}/tried" 2>/dev/null; then echo starting up; exit 1; fi'
    result = _run_entrypoint(tmp_path, database=late)

    assert result.returncode == 0
    assert "starting up" in result.stdout
    assert result.stdout.endswith("started\n")


@pytest.mark.parametrize("name", ["docker-compose.yml", "docker-compose.prod.yml"])
def test_the_logs_of_every_service_have_a_limit(name):
    content = (Path(settings.BASE_DIR) / name).read_text()
    head, services = content.split("\nvolumes:\n")[0].split("services:\n")
    blocks = re.findall(r"^  (\w+):\n((?:    .*\n|\n)+)", services + "\n", re.M)

    assert "\nx-logging: &logging\n" in "\n" + head
    assert re.search(r"^    max-size: \d+m\n    max-file: \"\d+\"\n", head, re.M)
    assert {"web", "db"} <= {service for service, _ in blocks}
    assert [service for service, block in blocks if "    logging: *logging\n" not in block] == []


@pytest.mark.parametrize("language", ["it", "en", "de", "fr", "es"])
def test_the_image_gets_the_compiled_translations_from_the_repository(tmp_path, language):
    """The Docker deploy compiles nothing: the files in the repository must be up to date."""
    folder = Path(settings.BASE_DIR) / "locale" / language / "LC_MESSAGES"
    compiled = tmp_path / "django.mo"
    subprocess.run(["msgfmt", "-o", compiled, folder / "django.po"], check=True)

    def catalog(path):
        with path.open("rb") as file:
            texts = dict(gettext.GNUTranslations(file)._catalog)
        texts.pop("", None)  # the header has the date
        return texts

    assert catalog(folder / "django.mo") == catalog(compiled)


def _run_script(tmp_path, name, pg_dump, docker="", args=None):
    """
    Run deploy/<name> in tmp_path. docker, git and sleep are stubs that list their calls.

    ``docker`` has more cases for the docker stub, such as a command that fails.
    """
    if args is None:
        args = ["--apply"] if name == "deploy.sh" else []
    shutil.copytree(Path(settings.BASE_DIR) / "deploy", tmp_path / "deploy")
    calls = tmp_path / "calls"
    calls.touch()
    stubs = {
        "docker": f'''case "$*" in
            {docker}
            *pg_dump*) {pg_dump} ;;
            *"ps -q web") echo container1 ;;
            "inspect "*container1) echo sha256:old ;;
        esac''',
        "git": "",
        "sleep": "",
    }
    (tmp_path / "bin").mkdir()
    for command, body in stubs.items():
        stub = tmp_path / "bin" / command
        stub.write_text(f'#!/bin/bash\necho "{command} $*" >> "{calls}"\n{body}\n')
        stub.chmod(0o755)

    result = subprocess.run(
        ["bash", f"deploy/{name}", *args],
        cwd=tmp_path,
        env={"PATH": f"{tmp_path / 'bin'}:{os.environ['PATH']}"},
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        timeout=60,
    )
    return result, calls.read_text(), list(tmp_path.glob("backups/*"))


def test_the_docker_deploy_changes_nothing_without_apply(tmp_path):
    result, calls, _ = _run_script(tmp_path, "deploy.sh", DUMP, args=[])

    assert result.returncode == 0, result.stdout
    assert str(tmp_path) in result.stdout
    assert "Nothing was changed" in result.stdout
    assert "deploy/deploy.sh --apply" in result.stdout
    assert calls == ""
    assert {path.name for path in tmp_path.iterdir()} == {"bin", "calls", "deploy"}


def test_the_dry_run_lists_the_steps_of_the_docker_deploy(tmp_path):
    (tmp_path / "dry").mkdir()
    (tmp_path / "real").mkdir()
    dry, _, _ = _run_script(tmp_path / "dry", "deploy.sh", DUMP, args=[])
    real, _, _ = _run_script(tmp_path / "real", "deploy.sh", DUMP)

    steps = re.findall(r"\[\d/6\] [^.\n]+", real.stdout)
    assert len(steps) == 6
    assert re.findall(r"\[\d/6\] [^.\n]+", dry.stdout) == steps


@pytest.mark.parametrize("args", [["--aply"], ["--apply", "now"], ["--force"]], ids=" ".join)
def test_the_docker_deploy_stops_at_an_unknown_option(tmp_path, args):
    result, calls, backups = _run_script(tmp_path, "deploy.sh", DUMP, args=args)

    assert result.returncode == 2
    assert "Usage: " in result.stdout
    assert calls == ""
    assert backups == []


both_scripts = pytest.mark.parametrize("name", ["deploy.sh", "backup.sh"])


@both_scripts
@pytest.mark.parametrize(
    "pg_dump",
    ["echo 'CREATE TABLE t ();'; exit 1", "exit 0", "echo 'CREATE TABLE t ();'"],
    ids=["fails-halfway", "empty-dump", "truncated-dump"],
)
def test_a_failed_backup_stops_the_script_and_leaves_no_file(tmp_path, name, pg_dump):
    result, calls, backups = _run_script(tmp_path, name, pg_dump)

    assert result.returncode != 0
    assert "ERROR: database backup failed" in result.stdout
    assert backups == []
    assert "git pull" not in calls
    assert "migrate" not in calls


@both_scripts
def test_a_good_backup_is_kept(tmp_path, name):
    result, calls, backups = _run_script(
        tmp_path,
        name,
        "echo 'CREATE TABLE t ();'; echo '-- PostgreSQL database dump complete'",
    )

    assert result.returncode == 0, result.stdout
    (backup,) = backups
    assert stat.S_IMODE(backup.stat().st_mode) == 0o600  # it holds personal data
    assert "CREATE TABLE t" in gzip.decompress(backup.read_bytes()).decode()
    if name == "deploy.sh":
        assert calls.index("pg_dump") < calls.index("git pull") < calls.index("migrate")


def test_backup_uses_the_database_of_the_compose_file():
    base = Path(settings.BASE_DIR)
    compose = (base / "docker-compose.prod.yml").read_text()
    backup = (base / "deploy" / "backup.sh").read_text()

    for name in ("POSTGRES_USER", "POSTGRES_DB"):
        default = re.search(rf"{name}=(\$\{{{name}:-\w+\}})", compose).group(1)
        assert default in backup


DUMP = "echo '-- PostgreSQL database dump complete'"
GO_BACK = "docker tag clubcms-app:previous clubcms-app"


def _docker_steps(calls):
    return [
        line.replace("compose -f docker-compose.prod.yml ", "")
        for line in calls.splitlines()
        if line.startswith("docker")
    ]


def _position(steps, start):
    return next(i for i, step in enumerate(steps) if step.startswith(start))


def test_a_good_deploy_keeps_the_image_of_before(tmp_path):
    result, calls, _ = _run_script(tmp_path, "deploy.sh", DUMP)
    steps = _docker_steps(calls)

    assert result.returncode == 0, result.stdout
    order = [
        "docker tag sha256:old clubcms-app:previous",
        "docker build web",
        "docker run --rm web python manage.py migrate",
        "docker run --rm web python manage.py collectstatic",
        "docker up -d --wait",
    ]
    positions = [_position(steps, step) for step in order]
    assert positions == sorted(positions)
    assert GO_BACK not in steps
    assert not [step for step in steps if step.startswith("docker down")]


@pytest.mark.parametrize("failing", ["migrate --noinput", "collectstatic", "up -d"])
def test_a_failed_deploy_goes_back_to_the_image_of_before(tmp_path, failing):
    # Fails once: the image of before works.
    broken = f'''*"{failing}"*) if mkdir "{tmp_path}/broken" 2>/dev/null; then exit 1; fi ;;'''
    result, calls, _ = _run_script(tmp_path, "deploy.sh", DUMP, broken)
    steps = _docker_steps(calls)

    assert result.returncode != 0
    after = steps[steps.index(GO_BACK) + 1:]
    # Static files again, because the new version has replaced their list.
    assert _position(after, "docker run --rm web python manage.py collectstatic") < _position(
        after, "docker up -d --wait"
    )
    assert "The earlier version is running" in result.stdout
    assert "backups/" in result.stdout
    assert not [step for step in steps if step.startswith("docker down")]


def test_a_failed_deploy_says_when_the_site_is_down(tmp_path):
    result, calls, _ = _run_script(tmp_path, "deploy.sh", DUMP, '*"up -d"*) exit 1 ;;')

    assert result.returncode != 0
    assert GO_BACK in _docker_steps(calls)
    assert "The site is down" in result.stdout
    assert "is running" not in result.stdout


def test_a_failed_first_deploy_has_nothing_to_go_back_to(tmp_path):
    result, calls, _ = _run_script(
        tmp_path, "deploy.sh", DUMP, '*"ps -q web") ;; "inspect "*) exit 1 ;; *"up -d"*) exit 1 ;;'
    )

    assert result.returncode != 0
    assert not [step for step in _docker_steps(calls) if step.startswith("docker tag")]
    assert "no earlier version" in result.stdout


def test_a_failed_build_changes_nothing(tmp_path):
    result, calls, _ = _run_script(tmp_path, "deploy.sh", DUMP, '*"build web") exit 1 ;;')
    steps = _docker_steps(calls)

    assert result.returncode != 0
    assert steps[-1] == "docker build web"
