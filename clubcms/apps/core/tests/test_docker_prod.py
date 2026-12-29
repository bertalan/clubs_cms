"""
T09 — Test configurazione Docker produzione.

Verifica che i file di deploy esistano e siano correttamente configurati.
"""

import gzip
import os
import re
import shutil
import stat
import subprocess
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


def _run_script(tmp_path, name, pg_dump):
    """Run deploy/<name> in tmp_path. docker, git and sleep are stubs that list their calls."""
    shutil.copytree(Path(settings.BASE_DIR) / "deploy", tmp_path / "deploy")
    calls = tmp_path / "calls"
    stubs = {
        "docker": f'case "$*" in *pg_dump*) {pg_dump} ;; *urllib*) echo 200 ;; esac',
        "git": "",
        "sleep": "",
    }
    (tmp_path / "bin").mkdir()
    for command, body in stubs.items():
        stub = tmp_path / "bin" / command
        stub.write_text(f'#!/bin/bash\necho "{command} $*" >> "{calls}"\n{body}\n')
        stub.chmod(0o755)

    result = subprocess.run(
        ["bash", f"deploy/{name}"],
        cwd=tmp_path,
        env={"PATH": f"{tmp_path / 'bin'}:{os.environ['PATH']}"},
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        timeout=60,
    )
    return result, calls.read_text(), list((tmp_path / "backups").iterdir())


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
