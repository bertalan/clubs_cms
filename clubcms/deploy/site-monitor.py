#!/usr/bin/env python3
"""
Ask the site if it works, and write to the administrator when it does not.

clubcms-monitor.timer starts it every two minutes. It uses only the standard
library, so it works while the site, its database, its worker and its packages do
not. It runs on the server of the site: if the whole server stops, nobody sends
the email.

    clubcms-monitor                 # asks once and says the answer, no email
    clubcms-monitor --apply         # counts the failures and sends the emails
    clubcms-monitor --test-email    # sends one email, to check the settings

One email after three failures in a row, one after three good answers in a row.

Settings, from the .env of the site. The systemd service passes only these, so a new
one goes in its list too:
    ALLOWED_HOSTS    the first one is the domain of the site
    MONITOR_EMAIL    who gets the emails, separated by commas
    MONITOR_URL      default: https://<first of ALLOWED_HOSTS>/health/
    EMAIL_HOST, EMAIL_PORT, EMAIL_USER, EMAIL_PASSWORD, DEFAULT_FROM_EMAIL

How to install it: docs/operations.md, "Know when the site does not work".
"""

import argparse
import http.client
import json
import os
import smtplib
import socket
import ssl
import sys
from datetime import datetime
from email.message import EmailMessage
from email.utils import formatdate, make_msgid
from pathlib import Path
from urllib.parse import urlsplit

RUNS = 3
SECONDS = 10


def main():
    parser = argparse.ArgumentParser(description="Ask the site if it works.")
    parser.add_argument("--apply", action="store_true", help="count the failures and send the emails")
    parser.add_argument("--test-email", action="store_true", help="send one email and stop")
    options = parser.parse_args()

    domain = os.environ.get("ALLOWED_HOSTS", "").split(",")[0].strip().lstrip("*.")
    url = os.environ.get("MONITOR_URL") or f"https://{domain}/health/"
    site = urlsplit(url).hostname
    if not site:
        return stop("ALLOWED_HOSTS has no domain: set MONITOR_URL")
    if options.apply or options.test_email:
        for name in ("MONITOR_EMAIL", "EMAIL_HOST"):
            if not os.environ.get(name, "").strip():
                return stop(f"{name} is empty: no email can leave")
    if options.test_email:
        text = f"The check of {url} can send emails. The site itself was not asked."
        return 0 if send(site, "Test of the site check", text) else 1

    problem = problem_of(url)
    print(f"{url}: {problem or 'the site works'}")
    if not options.apply:
        return 1 if problem else 0
    try:
        return follow_up(url, site, problem)
    except OSError as error:
        return stop(f"the count of the answers cannot be saved ({type(error).__name__})")


def stop(reason):
    print(f"ERROR: {reason}", file=sys.stderr)
    return 2


def recipients():
    return [part.strip() for part in os.environ.get("MONITOR_EMAIL", "").split(",") if part.strip()]


# -- The question ------------------------------------------------------------------


def problem_of(url):
    """What is wrong with the answer of the site, or an empty string."""
    try:
        status, body = ask(url)
    except ssl.SSLCertVerificationError as error:
        return f"certificate not valid ({error.verify_message})"
    except TimeoutError:
        return f"no answer within {SECONDS} seconds"
    except ConnectionRefusedError:
        return "the web server does not accept connections"
    except (OSError, http.client.HTTPException) as error:
        return f"no valid answer ({type(error).__name__})"
    if status != 200:
        return f"HTTP {status}"
    try:
        works = json.loads(body)["status"] == "ok"
    except (ValueError, KeyError, TypeError):
        works = False
    return "" if works else "an answer that does not come from the site"


def ask(url):
    """
    GET through the web server of this machine, whatever the DNS says.

    The certificate must still be valid for the domain, as for a visitor.
    """
    parts = urlsplit(url)
    port = parts.port or (443 if parts.scheme == "https" else 80)
    with socket.create_connection(("127.0.0.1", port), SECONDS) as connection:
        if parts.scheme == "https":
            context = ssl.create_default_context()
            connection = context.wrap_socket(connection, server_hostname=parts.hostname)
        with connection:
            client = http.client.HTTPConnection(parts.hostname, parts.port)
            client.sock = connection
            client.request("GET", parts.path or "/", headers={"User-Agent": "clubcms-monitor"})
            answer = client.getresponse()
            return answer.status, answer.read(1000)


# -- The count ---------------------------------------------------------------------


def follow_up(url, site, problem):
    """
    Send one email when the site has changed, RUNS answers in a row.

    ``down_since`` is empty while the site works. ``against`` counts the last
    answers that say the opposite, and ``first`` is the time of the first of them.
    """
    path = Path(os.environ.get("RUNTIME_DIRECTORY", "/run/clubcms-monitor")) / "state.json"
    old = read(path)
    if bool(problem) == bool(old["down_since"]):
        if old["against"]:
            write(path, old | {"against": 0, "first": ""})
        return 0

    now = datetime.now().astimezone().strftime("%Y-%m-%d %H:%M %Z")
    state = old | {"against": old["against"] + 1, "first": old["first"] or now}
    if state["against"] < RUNS:
        write(path, state)
        return 0

    # Written before sending: whatever happens next, no email leaves twice.
    down_since = state["first"] if problem else ""
    write(path, {"down_since": down_since, "against": 0, "first": ""})
    if problem:
        subject = "The site does not work"
        text = (
            f"{url} failed {RUNS} times in a row.\n"
            f"First failure: {state['first']}\nLast answer: {problem}\n\n"
            "You get one more email when the site works again, and none before."
        )
    else:
        subject = "The site works again"
        text = (
            f"{url} answers again.\n"
            f"First failure: {state['down_since']}\nFirst good answer: {state['first']}"
        )
    if send(site, subject, text):
        return 0
    write(path, state)  # the next run tries again
    return 1


def read(path):
    try:
        state = json.loads(path.read_text())
        return {
            "down_since": str(state["down_since"]),
            "against": int(state["against"]),
            "first": str(state["first"]),
        }
    except (OSError, ValueError, KeyError, TypeError):
        return {"down_since": "", "against": 0, "first": ""}


def write(path, state):
    partial = path.with_suffix(".partial")
    partial.write_text(json.dumps(state))
    partial.replace(path)


# -- The email ---------------------------------------------------------------------


def send(site, subject, text):
    """Send with the mail settings of the site. Returns whether the server took it."""
    message = EmailMessage()
    message["Subject"] = f"[{site}] {subject}"
    message["From"] = os.environ.get("DEFAULT_FROM_EMAIL") or f"noreply@{site}"
    message["To"] = ", ".join(recipients())
    message["Date"] = formatdate(localtime=True)
    message["Message-ID"] = make_msgid(domain=site)
    message["Auto-Submitted"] = "auto-generated"
    message.set_content(text)

    host = os.environ.get("EMAIL_HOST", "")
    user = os.environ.get("EMAIL_USER", "")
    taken = False
    try:
        port = int(os.environ.get("EMAIL_PORT") or 587)
        with smtplib.SMTP(host, port, timeout=SECONDS) as server:
            server.starttls(context=ssl.create_default_context())
            if user:
                server.login(user, os.environ.get("EMAIL_PASSWORD", ""))
            server.send_message(message)
            taken = True
    except (OSError, ValueError, smtplib.SMTPException) as error:
        # An error of the goodbye does not count: the email has left.
        if not taken:
            # Only the kind of error: the text of the server can repeat the user name.
            kind = " ".join([type(error).__name__, str(getattr(error, "smtp_code", ""))])
            print(f"ERROR: email not sent: {kind.strip()}", file=sys.stderr)
            return False
    print(f"Email sent: {subject}")
    return True


if __name__ == "__main__":
    sys.exit(main())
