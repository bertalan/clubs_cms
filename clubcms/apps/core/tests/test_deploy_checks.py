"""
Production deployment readiness checks.

Verifies that prod settings are secure and all deployment
prerequisites are met without actually loading prod settings.
"""

import gzip
import os
import re
import stat
import subprocess
from pathlib import Path

import pytest
from django.test import TestCase


BASE_DIR = Path(__file__).resolve().parent.parent.parent.parent


class TestProductionSettings(TestCase):
    """Verify production settings file has required security settings."""

    def setUp(self):
        prod_path = BASE_DIR / "clubcms" / "settings" / "prod.py"
        self.prod_content = prod_path.read_text()

    def test_debug_false(self):
        self.assertIn("DEBUG = False", self.prod_content)

    def test_secret_key_from_env(self):
        # Must use env var, not hardcoded
        self.assertIn('os.environ["SECRET_KEY"]', self.prod_content)
        self.assertNotIn("django-insecure", self.prod_content)

    def test_ssl_redirect(self):
        self.assertIn("SECURE_SSL_REDIRECT = True", self.prod_content)

    def test_hsts(self):
        self.assertIn("SECURE_HSTS_SECONDS", self.prod_content)
        # Must be at least 1 year
        self.assertIn("31536000", self.prod_content)

    def test_secure_cookies(self):
        self.assertIn("SESSION_COOKIE_SECURE = True", self.prod_content)
        self.assertIn("CSRF_COOKIE_SECURE = True", self.prod_content)

    def test_csrf_cookie_httponly(self):
        self.assertIn("CSRF_COOKIE_HTTPONLY = True", self.prod_content)

    def test_x_frame_options(self):
        self.assertIn('X_FRAME_OPTIONS = "DENY"', self.prod_content)

    def test_allowed_hosts_from_env(self):
        self.assertIn("ALLOWED_HOSTS", self.prod_content)
        self.assertIn("os.environ", self.prod_content)

    def test_email_backend_smtp(self):
        self.assertIn("smtp.EmailBackend", self.prod_content)

    def test_whitenoise_configured(self):
        self.assertIn("WhiteNoiseMiddleware", self.prod_content)
        self.assertIn("CompressedManifestStaticFilesStorage", self.prod_content)


class TestStaticFiles(TestCase):
    """Verify static assets exist for deployment."""

    def test_base_css_exists(self):
        css = BASE_DIR / "static" / "css" / "base.css"
        self.assertTrue(css.exists(), "base.css must exist")

    def test_all_theme_css_exist(self):
        themes = ["velocity", "heritage", "terra", "zen", "clubs", "tricolore"]
        for theme in themes:
            css = BASE_DIR / "static" / "css" / "themes" / theme / "main.css"
            self.assertTrue(css.exists(), f"Theme CSS missing: {theme}")


class TestTranslations(TestCase):
    """Verify translation files are compiled."""

    def test_mo_files_exist(self):
        languages = ["it", "en", "de", "fr", "es"]
        for lang in languages:
            mo = BASE_DIR / "locale" / lang / "LC_MESSAGES" / "django.mo"
            self.assertTrue(mo.exists(), f"Compiled translation missing: {lang}")

    def test_po_files_exist(self):
        languages = ["it", "en", "de", "fr", "es"]
        for lang in languages:
            po = BASE_DIR / "locale" / lang / "LC_MESSAGES" / "django.po"
            self.assertTrue(po.exists(), f"Source translation missing: {lang}")


class TestDockerfiles(TestCase):
    """Verify Docker deployment files exist."""

    def test_dockerfile_exists(self):
        self.assertTrue(
            (BASE_DIR / "Dockerfile").exists(),
            "Dockerfile must exist",
        )

    def test_docker_compose_exists(self):
        self.assertTrue(
            (BASE_DIR / "docker-compose.yml").exists(),
            "docker-compose.yml must exist",
        )

    def test_entrypoint_exists(self):
        self.assertTrue(
            (BASE_DIR / "entrypoint.sh").exists(),
            "entrypoint.sh must exist",
        )

    def test_requirements_exists(self):
        self.assertTrue(
            (BASE_DIR / "requirements.txt").exists(),
            "requirements.txt must exist",
        )


class TestSecurityMiddleware(TestCase):
    """Verify security middleware is in dev settings (base)."""

    def test_security_middleware_present(self):
        from django.conf import settings
        self.assertIn(
            "django.middleware.security.SecurityMiddleware",
            settings.MIDDLEWARE,
        )

    def test_csrf_middleware_present(self):
        from django.conf import settings
        self.assertIn(
            "django.middleware.csrf.CsrfViewMiddleware",
            settings.MIDDLEWARE,
        )

    def test_clickjacking_middleware_present(self):
        from django.conf import settings
        self.assertIn(
            "django.middleware.clickjacking.XFrameOptionsMiddleware",
            settings.MIDDLEWARE,
        )


# --------------------------------------------------------------------------
# deploy/clubs.betabi.it: the bare metal deploy
# --------------------------------------------------------------------------

BARE_METAL = BASE_DIR / "deploy" / "clubs.betabi.it"
SERVER_DIR = "/www/wwwroot/clubs.betabi.it"
DUMP = """
echo 'CREATE TABLE t ();'
echo '-- PostgreSQL database dump complete'
"""


def _run_deploy(tmp_path, pg_dump=DUMP, env="", scheme="postgres", password="secret"):
    """
    Run a copy of deploy.sh on a fake server under tmp_path.

    Every command that reaches the network, the system or Django is a stub that
    writes its arguments to a list. ``ssh`` runs the remote script in a local
    bash, so the quoting of the heredoc is tested too.
    """
    server = tmp_path / "server"
    (server / "clubcms" / "clubcms").mkdir(parents=True, exist_ok=True)
    (server / "venv" / "bin").mkdir(parents=True)
    (server / "venv" / "bin" / "activate").touch()
    (server / ".env").write_text(
        f"DATABASE_URL={scheme}://club:{password}@127.0.0.1:5432/clubdb\n" + env
    )

    script = tmp_path / "deploy.sh"
    script.write_text(
        (BARE_METAL / "deploy.sh")
        .read_text()
        .replace(SERVER_DIR, str(server))
        .replace("/var/log/clubcms", str(tmp_path / "log"))
    )

    stubs = {
        "ssh": "exec bash",
        "pg_dump": pg_dump,
        "curl": "echo 200",
        **dict.fromkeys(
            ["git", "pip", "python", "chown", "systemctl", "systemd-run",
             "journalctl", "ps", "sleep"],
            "",
        ),
    }
    calls = tmp_path / "calls"
    (tmp_path / "bin").mkdir()
    for name, body in stubs.items():
        stub = tmp_path / "bin" / name
        stub.write_text(f'#!/bin/bash\necho "{name} $*" >> "{calls}"\n{body}\n')
        stub.chmod(0o755)

    result = subprocess.run(
        ["bash", str(script)],
        env={"PATH": f"{tmp_path / 'bin'}:{os.environ['PATH']}", "HOME": str(tmp_path)},
        capture_output=True,
        text=True,
        timeout=60,
    )
    return result, calls.read_text().splitlines(), server


@pytest.mark.parametrize(
    "pg_dump",
    [
        "echo 'CREATE TABLE t ();'; echo 'server closed the connection' >&2; exit 1",
        "exit 1",
        "exit 0",
        "echo 'CREATE TABLE t ();'",
    ],
    ids=["fails-halfway", "fails-at-once", "empty-dump", "truncated-dump"],
)
def test_deploy_stops_before_any_change_when_the_backup_fails(tmp_path, pg_dump):
    result, calls, server = _run_deploy(tmp_path, pg_dump)

    assert result.returncode != 0
    assert "ERRORE: backup" in result.stdout
    assert not [c for c in calls if c.startswith(("git pull", "pip", "python", "systemctl"))]
    assert list((server / "backups").iterdir()) == []


def test_deploy_shows_why_the_backup_failed(tmp_path):
    result, _, _ = _run_deploy(tmp_path, "echo 'password rejected' >&2; exit 1")

    assert "password rejected" in result.stdout


@pytest.mark.parametrize("scheme", ["postgres", "postgresql"])
@pytest.mark.parametrize(
    ("password", "plain"), [("secret", "secret"), ("p%40ss%3A", "p@ss:"), ("100%", "100%")]
)
def test_the_backup_reads_the_same_address_as_django(tmp_path, scheme, password, plain):
    dump = 'echo "-- [$PGPASSWORD]"\n' + DUMP
    result, calls, server = _run_deploy(tmp_path, dump, scheme=scheme, password=password)

    assert result.returncode == 0, result.stdout
    assert "pg_dump -w -U club -h 127.0.0.1 -p 5432 clubdb" in calls
    (backup,) = (server / "backups").iterdir()
    assert f"-- [{plain}]" in gzip.decompress(backup.read_bytes()).decode()


def test_deploy_makes_the_backup_first(tmp_path):
    result, calls, server = _run_deploy(tmp_path)

    assert result.returncode == 0, result.stdout
    steps = [
        next(i for i, call in enumerate(calls) if call.startswith(step))
        for step in ("pg_dump", "git pull", "pip install", "python manage.py migrate",
                     "systemctl restart clubcms")
    ]
    assert steps == sorted(steps)
    (backup,) = (server / "backups").iterdir()
    assert stat.S_IMODE(backup.stat().st_mode) == 0o600  # it holds personal data
    assert re.fullmatch(r"db_\d{8}_\d{6}\.sql\.gz", backup.name)
    assert "CREATE TABLE t" in gzip.decompress(backup.read_bytes()).decode()


@pytest.mark.parametrize(
    ("env", "folder"),
    [
        ("", "clubcms/clubcms/private_media"),  # .env older than the setting
        (f"PRIVATE_MEDIA_ROOT={SERVER_DIR}/private_media\n", "private_media"),
    ],
    ids=["default", "from-env"],
)
def test_deploy_adds_the_private_media_folder(tmp_path, env, folder):
    env = env.replace(SERVER_DIR, str(tmp_path / "server"))
    result, calls, server = _run_deploy(tmp_path, env=env)

    assert result.returncode == 0, result.stdout
    private = server / folder
    assert stat.S_IMODE(private.stat().st_mode) == 0o700
    assert f"chown -R -h clubcms:www {private}" in calls
    assert (server / ".env").read_text().endswith("/clubdb\n" + env)


@pytest.mark.parametrize("value", ["/", "/srv/photos"])
def test_deploy_leaves_an_unexpected_private_media_folder_alone(tmp_path, value):
    result, calls, _ = _run_deploy(tmp_path, env=f"PRIVATE_MEDIA_ROOT={value}\n")

    assert result.returncode == 0, result.stdout
    assert "AVVISO: PRIVATE_MEDIA_ROOT" in result.stdout
    assert not [c for c in calls if c.startswith("chown") and c.endswith(f" {value}")]


@pytest.mark.parametrize(
    "folder",
    [
        "media",
        "media/private_media",
        "staticfiles/private_media",
        "clubcms/clubcms/media/private_media",  # MEDIA_ROOT, a link to media/
        "clubcms/../media/private_media",
        "photos/private_media",  # a link into media/
    ],
)
def test_deploy_refuses_a_private_folder_that_nginx_serves(tmp_path, folder):
    server = tmp_path / "server"
    (server / "media" / "photos").mkdir(parents=True)
    (server / "clubcms" / "clubcms").mkdir(parents=True)
    (server / "clubcms" / "clubcms" / "media").symlink_to(server / "media")
    (server / "photos").symlink_to(server / "media" / "photos")

    result, calls, _ = _run_deploy(tmp_path, env=f"PRIVATE_MEDIA_ROOT={server}/{folder}\n")

    assert result.returncode != 0
    assert "ERRORE: PRIVATE_MEDIA_ROOT" in result.stdout
    # Stopped before the backup: nothing has changed.
    assert not [c for c in calls if c.startswith(("pg_dump", "git pull", "python", "chown"))]


def test_deploy_ends_with_the_one_time_steps_in_order(tmp_path):
    result, calls, _ = _run_deploy(tmp_path)

    note = result.stdout.split("=== Deploy completato")[1]
    steps = [
        "cms rebuild_references_index",
        "cms update_index",
        "cms clean_photo_uploads ",
        "cms clean_photo_uploads --apply",
        "cms remove_card_files ",
        "cms remove_card_files --delete",
        "cache.clear()",
        "Galleria",
    ]
    positions = [note.index(step) for step in steps]
    assert positions == sorted(positions)
    assert not [c for c in calls if "clean_photo_uploads" in c or "remove_card_files" in c]


def test_the_one_time_steps_run_as_the_service_user(tmp_path):
    result, _, server = _run_deploy(tmp_path)
    note = result.stdout.split("=== Deploy completato")[1]

    # Paste the note in a shell, as the operator does. The stubs list the calls.
    commands = [line for line in note.splitlines() if line.startswith("  c")]
    calls = tmp_path / "calls"
    calls.write_text("")
    subprocess.run(
        ["bash", "-e"],
        input="\n".join(commands),
        env={"PATH": f"{tmp_path / 'bin'}:{os.environ['PATH']}"},
        text=True,
        check=True,
        timeout=60,
    )

    lines = calls.read_text().splitlines()
    assert len(lines) == 7
    for line in lines:
        assert line.startswith("systemd-run ")
        assert "--uid=clubcms --gid=www" in line
        assert f"EnvironmentFile={server}/.env" in line
        assert f"WorkingDirectory={server}/clubcms/clubcms" in line
        assert f"{server}/venv/bin/python manage.py " in line
    assert lines[-1].endswith("from django.core.cache import cache; cache.clear()")


def test_first_installation_creates_the_private_media_folder():
    setup = (BARE_METAL / "deploy.sh").read_text().split("ENDSSH")[1]

    assert 'chmod 700 "$DOMAIN_DIR/private_media"' in setup
    assert re.search(r'chown -R -h clubcms:www .*"\$DOMAIN_DIR/private_media"', setup)


def test_env_example_keeps_private_media_out_of_the_public_folders():
    env = (BARE_METAL / ".env.example").read_text()

    assert f"\nPRIVATE_MEDIA_ROOT={SERVER_DIR}/private_media\n" in env


both_vhosts = pytest.mark.parametrize(
    "vhost",
    [BARE_METAL / "nginx.conf", BASE_DIR / "deploy" / "nginx.conf"],
    ids=["bare-metal", "docker"],
)


def _nginx_locations(vhost):
    conf = vhost.read_text()
    https = conf[conf.index("listen 443"):]
    return conf, dict(re.findall(r"\n    location ([^{]+) \{\n(.*?)\n    \}", https, re.S))


@both_vhosts
def test_nginx_hides_the_old_card_images(vhost):
    _, locations = _nginx_locations(vhost)

    assert "return 404;" in locations["^~ /media/members/"]
    names = list(locations)
    assert names.index("^~ /media/members/") < names.index("/media/")


@both_vhosts
@pytest.mark.parametrize("path", ["/static/", "/media/"])
def test_nginx_repeats_the_security_headers(vhost, path):
    # A block with its own add_header does not inherit those of the server.
    _, locations = _nginx_locations(vhost)

    for header in (
        "X-Content-Type-Options nosniff",
        "X-Frame-Options DENY",
        "Referrer-Policy strict-origin-when-cross-origin",
        "Strict-Transport-Security",
    ):
        assert f"add_header {header}" in locations[path]


@both_vhosts
def test_nginx_never_runs_an_uploaded_file_as_a_page(vhost):
    conf, locations = _nginx_locations(vhost)

    assert "add_header Content-Security-Policy $clubs_media_csp always;" in locations["/media/"]
    pattern, policy = re.search(
        r'map \$sent_http_content_type \$clubs_media_csp \{.*?"~\*(.+?)"\s+"(.+?)";', conf, re.S
    ).groups()
    assert policy == "default-src 'none'; style-src 'unsafe-inline'; sandbox"
    for active in ("text/html", "image/svg+xml", "text/xml", "application/xhtml+xml"):
        assert re.search(pattern, active)
    for passive in ("image/jpeg", "application/pdf", "video/mp4"):
        assert not re.search(pattern, passive)


@both_vhosts
def test_nginx_does_not_know_the_private_media_folder(vhost):
    conf, _ = _nginx_locations(vhost)

    assert "private_media" not in conf
