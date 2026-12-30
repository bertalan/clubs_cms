"""
deploy/site-monitor.py with a fake site and a fake mail server.

The script runs without site-packages, as on a server whose packages are broken.
"""

import base64
import email
import json
import os
import re
import shlex
import socket
import socketserver
import ssl
import subprocess
import sys
import threading
from datetime import datetime, timedelta, timezone
from email.header import decode_header, make_header
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID
from django.conf import settings

DEPLOY = Path(settings.BASE_DIR) / "deploy"
SCRIPT = DEPLOY / "site-monitor.py"
UNITS = DEPLOY / "clubs.betabi.it"
PASSWORD = "very-secret-password"
RUNS = 3


@pytest.fixture(scope="module")
def certificate(tmp_path_factory):
    """For club.example and localhost, as a file with the key and the certificate."""
    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "club.example")])
    now = datetime.now(timezone.utc)
    names = [x509.DNSName("club.example"), x509.DNSName("localhost")]
    made = (
        x509.CertificateBuilder()
        .subject_name(name)
        .issuer_name(name)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - timedelta(days=1))
        .not_valid_after(now + timedelta(days=1))
        .add_extension(x509.SubjectAlternativeName(names), critical=False)
        .add_extension(x509.BasicConstraints(ca=True, path_length=None), critical=True)
        .sign(key, hashes.SHA256())
    )
    path = tmp_path_factory.mktemp("tls") / "both.pem"
    path.write_bytes(
        key.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        )
        + made.public_bytes(serialization.Encoding.PEM)
    )
    return path


@pytest.fixture(scope="module")
def tls(certificate):
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain(certificate)
    return context


def serve(server):
    thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.02})
    thread.daemon = True
    thread.start()
    return server


class FakeSite(HTTPServer):
    status = 200
    body = b'{"status": "ok"}'
    silent = False

    def __init__(self, tls):
        super().__init__(("127.0.0.1", 0), FakePage)
        self.socket = tls.wrap_socket(self.socket, server_side=True)
        self.asked = []

    def handle_error(self, request, client_address):
        """A client that refuses the certificate is part of the tests."""


class FakePage(BaseHTTPRequestHandler):
    def do_GET(self):
        self.server.asked.append((self.headers["Host"], self.path))
        self.send_response(self.server.status)
        self.end_headers()
        self.wfile.write(self.server.body)

    def log_message(self, *args):
        pass


class FakeMail(socketserver.ThreadingTCPServer):
    daemon_threads = True
    refuses = False
    rude = False

    def __init__(self, tls):
        super().__init__(("127.0.0.1", 0), FakeMailbox)
        self.tls = tls
        self.received = []
        self.in_clear = []


class FakeMailbox(socketserver.StreamRequestHandler):
    def reply(self, *lines):
        for line in lines:
            self.wfile.write(line.encode() + b"\r\n")

    def handle(self):
        secure = False
        self.reply("220 fake")
        while line := self.rfile.readline().decode().strip():
            command = line.split()[0].upper()
            if not secure:
                self.server.in_clear.append(command)
            if command == "EHLO":
                self.reply("250-fake", "250 AUTH PLAIN" if secure else "250 STARTTLS")
            elif command == "STARTTLS":
                self.reply("220 go")
                self.request = self.server.tls.wrap_socket(self.request, server_side=True)
                self.rfile = self.request.makefile("rb")
                self.wfile = self.request.makefile("wb", buffering=0)
                secure = True
            elif command == "AUTH":
                sent = base64.b64decode(line.split()[2]).decode().split("\0")[1:]
                good = sent == ["robot@club.example", PASSWORD]
                self.reply("235 in" if good else "535 no")
            elif command == "MAIL" and self.server.refuses:
                self.reply("451 try later")
            elif command == "DATA":
                self.reply("354 go")
                data = b""
                while (part := self.rfile.readline()) != b".\r\n":
                    data += part
                self.server.received.append(email.message_from_bytes(data))
                self.reply("250 taken")
            elif command == "QUIT":
                self.reply("421 busy" if self.server.rude else "221 bye")
                return
            else:
                self.reply("250 ok")


@pytest.fixture()
def site(tls):
    server = serve(FakeSite(tls))
    yield server
    server.shutdown()
    server.server_close()


@pytest.fixture()
def mail(tls):
    server = serve(FakeMail(tls))
    yield server
    server.shutdown()
    server.server_close()


@pytest.fixture()
def environment(tmp_path, certificate, site, mail):
    folder = tmp_path / "state"
    folder.mkdir()
    return {
        "PATH": os.environ["PATH"],
        "SSL_CERT_FILE": str(certificate),
        "RUNTIME_DIRECTORY": str(folder),
        "ALLOWED_HOSTS": "club.example,www.club.example",
        "MONITOR_URL": f"https://club.example:{site.server_port}/health/",
        "MONITOR_EMAIL": "admin@club.example, second@club.example",
        "EMAIL_HOST": "localhost",
        "EMAIL_PORT": str(mail.server_address[1]),
        "EMAIL_USER": "robot@club.example",
        "EMAIL_PASSWORD": PASSWORD,
        "DEFAULT_FROM_EMAIL": "The Club <robot@club.example>",
    }


@pytest.fixture()
def monitor(environment):
    """Run the script. Its output never has the password."""

    def run(*options, script=SCRIPT, **changes):
        env = {name: value for name, value in (environment | changes).items() if value is not None}
        result = subprocess.run(
            [sys.executable, "-I", "-S", str(script), *options],
            env=env,
            capture_output=True,
            text=True,
            timeout=40,
        )
        assert PASSWORD not in result.stdout + result.stderr
        assert "Traceback" not in result.stderr
        return result

    return run


def times(count, run, *options):
    return [run(*options).returncode for _ in range(count)]


def subjects(mail):
    return [str(make_header(decode_header(message["Subject"]))) for message in mail.received]


# -- By hand --------------------------------------------------------------------


def test_without_options_it_only_says_what_it_sees(monitor, site, mail, environment):
    good = monitor()
    site.status = 503
    bad = [monitor() for _ in range(RUNS + 1)][-1]

    assert (good.returncode, bad.returncode) == (0, 1)
    assert "the site works" in good.stdout
    assert "HTTP 503" in bad.stdout
    assert mail.received == []
    assert list(Path(environment["RUNTIME_DIRECTORY"]).iterdir()) == []


def test_it_asks_the_server_itself_with_the_name_of_the_site(monitor, site):
    """club.example is not in the DNS: the request goes to this machine."""
    monitor()

    assert site.asked == [(f"club.example:{site.server_port}", "/health/")]


def test_the_test_email_checks_the_mail_settings(monitor, mail):
    result = monitor("--test-email")

    assert result.returncode == 0
    (message,) = mail.received
    assert message["To"] == "admin@club.example, second@club.example"
    assert message["From"] == "The Club <robot@club.example>"
    assert mail.in_clear == ["EHLO", "STARTTLS"]


# -- With the timer ---------------------------------------------------------------


def test_one_email_after_some_failures_and_one_when_it_works_again(monitor, site, mail):
    assert times(2, monitor, "--apply") == [0, 0]
    site.status = 503

    times(RUNS - 1, monitor, "--apply")
    assert mail.received == []
    times(5, monitor, "--apply")
    assert subjects(mail) == ["[club.example] The site does not work"]
    text = mail.received[0].get_payload()
    assert "HTTP 503" in text
    assert "https://club.example" in text

    site.status = 200
    times(5, monitor, "--apply")
    assert subjects(mail)[1:] == ["[club.example] The site works again"]


def test_a_short_stop_sends_nothing(monitor, site, mail):
    for _ in range(3):
        site.status = 502
        times(RUNS - 1, monitor, "--apply")
        site.status = 200
        monitor("--apply")

    assert mail.received == []


def test_a_site_that_comes_and_goes_does_not_send_an_email_each_time(monitor, site, mail):
    site.status = 503
    times(RUNS, monitor, "--apply")
    for _ in range(3):
        site.status = 200
        monitor("--apply")
        site.status = 503
        times(RUNS, monitor, "--apply")

    assert len(mail.received) == 1


def test_an_email_that_cannot_leave_is_tried_again(monitor, site, mail):
    site.status = 503
    mail.refuses = True
    assert times(RUNS + 1, monitor, "--apply") == [0, 0, 1, 1]

    mail.refuses = False
    times(3, monitor, "--apply")

    assert len(mail.received) == 1


def test_an_error_after_the_email_has_left_does_not_send_it_again(monitor, site, mail):
    site.status = 503
    mail.rude = True

    times(RUNS + 3, monitor, "--apply")

    assert len(mail.received) == 1


def test_without_the_place_for_the_count_it_fails_without_emails(monitor, site, mail, tmp_path):
    site.status = 503

    missing = str(tmp_path / "missing")
    codes = [monitor("--apply", RUNTIME_DIRECTORY=missing).returncode for _ in range(RUNS + 1)]

    assert codes == [2] * (RUNS + 1)
    assert mail.received == []


def test_a_damaged_count_starts_again(monitor, site, mail, environment):
    (Path(environment["RUNTIME_DIRECTORY"]) / "state.json").write_text("[broken")
    site.status = 503

    times(RUNS, monitor, "--apply")

    assert len(mail.received) == 1


# -- What counts as a failure -----------------------------------------------------


def test_nobody_listens(monitor, environment):
    with socket.socket() as free:
        free.bind(("127.0.0.1", 0))
        port = free.getsockname()[1]

    result = monitor(MONITOR_URL=f"https://club.example:{port}/health/")

    assert result.returncode == 1
    assert "does not accept connections" in result.stdout


def test_a_server_that_never_answers(monitor, tmp_path):
    impatient = tmp_path / "impatient.py"
    impatient.write_text(SCRIPT.read_text().replace("SECONDS = 10\n", "SECONDS = 1\n"))
    with socket.create_server(("127.0.0.1", 0)) as mute:
        url = f"http://club.example:{mute.getsockname()[1]}/health/"

        result = monitor(script=impatient, MONITOR_URL=url)

    assert result.returncode == 1
    assert "no answer within 1 seconds" in result.stdout


def test_a_certificate_of_somebody_else(monitor, site):
    result = monitor(MONITOR_URL=f"https://other.example:{site.server_port}/health/")

    assert result.returncode == 1
    assert "certificate" in result.stdout


@pytest.mark.parametrize("body", [b"<h1>Welcome</h1>", b'{"status": "error"}', b"[]", b"\xff"])
def test_another_page_in_place_of_the_site(monitor, site, body):
    site.body = body

    assert monitor().returncode == 1


def test_a_redirect_is_not_the_site(monitor, site):
    site.status = 302

    assert "HTTP 302" in monitor().stdout


# -- Settings ---------------------------------------------------------------------


@pytest.mark.parametrize("name", ["MONITOR_EMAIL", "EMAIL_HOST"])
def test_a_missing_setting_is_named(monitor, name):
    result = monitor("--apply", **{name: None})

    assert result.returncode == 2
    assert name in result.stderr


@pytest.mark.parametrize("hosts", ["club.org,www.club.org", " .club.org", "*.club.org"])
def test_the_address_comes_from_the_domain_of_the_site(monitor, hosts):
    result = monitor(MONITOR_URL=None, ALLOWED_HOSTS=hosts)

    assert "https://club.org/health/" in result.stdout


def test_without_a_domain_the_address_is_needed(monitor):
    result = monitor(MONITOR_URL=None, ALLOWED_HOSTS="*")

    assert result.returncode == 2
    assert "MONITOR_URL" in result.stderr


# -- systemd ----------------------------------------------------------------------


def test_the_service_does_not_depend_on_the_site():
    service = (UNITS / "clubcms-monitor.service").read_text()

    assert "/usr/bin/python3 -I /usr/local/sbin/clubcms-monitor --apply" in service
    for word in ("Requires=", "BindsTo=", "After=", "PartOf=", "venv"):
        assert word not in service
    # In memory, so that a full disk does not stop the emails.
    assert "RuntimeDirectory=clubcms-monitor" in service
    assert "RuntimeDirectoryPreserve=yes" in service


def test_the_service_has_a_fixed_user_with_few_rights():
    lines = (UNITS / "clubcms-monitor.service").read_text().splitlines()

    # Not a temporary user: on some servers the program cannot start with one.
    assert not [line for line in lines if line.startswith("DynamicUser=")]
    assert {
        "User=clubcms",
        "Group=www",
        "NoNewPrivileges=yes",
        "PrivateTmp=yes",
        "ProtectHome=read-only",
        "RestrictSUIDSGID=yes",
        "ProtectSystem=strict",
    } <= set(lines)


def test_the_service_receives_only_the_settings_it_needs(tmp_path):
    """The .env of the site also has the keys of the database and of the payments."""
    service = (UNITS / "clubcms-monitor.service").read_text()
    [source] = re.findall(r"^EnvironmentFile=-(.+)$", service, re.M)
    [command] = re.findall(r"^ExecStartPre=\+(.+)$", service, re.M)
    needed = set(re.findall(r"""environ\.get\(\s*"(\w+)\"""", SCRIPT.read_text()))
    needed.remove("RUNTIME_DIRECTORY")  # systemd sets it
    assert {"MONITOR_EMAIL", "EMAIL_PASSWORD"} <= needed
    site_env, own_env = tmp_path / ".env", tmp_path / "own.env"
    secrets = ["SECRET_KEY", "DATABASE_URL", "STRIPE_KEY", "MY_EMAIL_HOST", "EMAIL_HOST_KEY"]
    site_env.write_text("".join(f'{name}="a b"\n' for name in [*secrets, *sorted(needed)]))

    command = command.replace("/www/wwwroot/clubs.betabi.it/.env", str(site_env))
    subprocess.run(shlex.split(command.replace(source, str(own_env))), check=True)

    assert own_env.read_text() == "".join(f'{name}="a b"\n' for name in sorted(needed))
    assert own_env.stat().st_mode & 0o777 == 0o600


def test_the_timer_starts_the_service_often():
    timer = (UNITS / "clubcms-monitor.timer").read_text()

    assert "OnUnitActiveSec=2min" in timer
    assert "WantedBy=timers.target" in timer


def test_the_state_file_has_no_secrets(monitor, site, environment):
    site.status = 503
    monitor("--apply")

    state = json.loads((Path(environment["RUNTIME_DIRECTORY"]) / "state.json").read_text())
    assert set(state) == {"down_since", "against", "first"}
