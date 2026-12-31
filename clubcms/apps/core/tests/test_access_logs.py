"""The access logs show the page and not what follows the "?": an address can hold a token."""

import re
from datetime import timedelta
from io import BytesIO
from pathlib import Path

import pytest
from gunicorn.config import Config
from gunicorn.glogging import Logger

BASE = Path(__file__).resolve().parents[3]
ADDRESS = "/en/events/my-events/calendar.ics"
SECRET = "uid=7&token=a-secret"


@pytest.fixture
def config():
    """What gunicorn reads in the folder where it starts, in the container and without it."""
    namespace = {}
    path = BASE / "gunicorn.conf.py"
    exec(compile(path.read_text(), str(path), "exec"), namespace)
    config = Config()
    for key, value in namespace.items():
        if key in config.settings:
            config.set(key, value)
    return config


class Answer:
    status = "200 OK"
    sent = 512
    headers = ()


class Request:
    headers = (("USER-AGENT", "Calendar/1.0"), ("REFERER", f"https://example.org/?{SECRET}"))


def test_gunicorn_does_not_log_the_token_of_a_calendar(config, monkeypatch):
    config.set("accesslog", "-")
    logger = Logger(config)
    lines = []
    monkeypatch.setattr(
        logger.access_log, "info", lambda line, values: lines.append(line % values)
    )
    environ = {
        "REMOTE_ADDR": "192.0.2.1",
        "REQUEST_METHOD": "GET",
        "RAW_URI": f"{ADDRESS}?{SECRET}",
        "PATH_INFO": ADDRESS,
        "QUERY_STRING": SECRET,
        "SERVER_PROTOCOL": "HTTP/1.1",
        "HTTP_REFERER": f"https://example.org/?{SECRET}",
        "HTTP_USER_AGENT": "Calendar/1.0",
        "wsgi.input": BytesIO(),
    }

    logger.access(Answer, Request, environ, timedelta(seconds=1))

    [line] = lines
    assert "a-secret" not in line
    # What the log is for is still there.
    for part in ("192.0.2.1", f"GET {ADDRESS} HTTP/1.1", "200", "512", "Calendar/1.0"):
        assert part in line


def test_no_start_of_gunicorn_changes_the_format():
    """A flag on the command line would win over gunicorn.conf.py."""
    starts = [
        "docker-compose.prod.yml",
        "deploy/clubs.betabi.it/clubcms.service",
        "deploy/clubs.betabi.it/deploy.sh",
    ]
    for name in starts:
        text = (BASE / name).read_text()
        assert "gunicorn clubcms.wsgi:application" in text
        assert "--access-logformat" not in text


@pytest.mark.parametrize(
    "conf, log",
    [
        ("nginx.conf", "/var/log/nginx/access.log"),
        ("clubs.betabi.it/nginx.conf", "/www/wwwlogs/clubs.betabi.it.log"),
    ],
)
def test_nginx_does_not_log_it_either(conf, log):
    text = (BASE / "deploy" / conf).read_text()
    [(name, line)] = re.findall(r"log_format (\w+) (.*?);\n", text, re.DOTALL)
    servers = text.split("\nserver {")[1:]

    # In each server: the settings around them have an access_log of their own.
    assert len(servers) == 2
    assert all(re.search(rf"\n    access_log +{log} {name};", one) for one in servers)
    assert "$uri" in line
    assert not re.search(r"\$(request|request_uri|args|query_string|http_referer)\b", line)
