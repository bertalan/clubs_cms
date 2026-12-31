"""
Does the database answer? entrypoint.sh asks until it does.

    python -m clubcms.database_check

Prints nothing and exits with 0 when it does, or one line with the reason and 1.
"""

import os
import sys

import psycopg
from django.core.exceptions import ImproperlyConfigured

# What the driver says -> what the log gets. The words of the driver never reach
# the log: they quote pieces of the address, and in a badly written one any piece
# can be the password.
REASONS = (
    ("password authentication failed", "the server refuses the user or the password"),
    ("does not exist", "the server has no database or no user with that name"),
    ("pg_hba.conf", "the server does not accept this user from here, see its pg_hba.conf"),
    ("failed to resolve host", "the name of the host is unknown"),
    ("Connection refused", "nothing answers at that host and port"),
    ("closed the connection", "nothing answers at that host and port"),
    ("timeout expired", "nothing answers at that host and port"),
    ("the database system is", "the server is starting or stopping"),
    ("too many", "the server has no free connection"),
)


def find_problem(url):
    """Why the site cannot connect to the database at ``url``, or an empty string."""
    if not url:
        return "DATABASE_URL is empty"
    try:
        # The settings read DATABASE_URL as soon as they are imported.
        from clubcms.settings.base import database_from_url

        # The same reading as the site, not the one of the driver.
        database = database_from_url(url)
    except ImproperlyConfigured as error:
        return str(error)  # written in the settings, without the address

    port = database["PORT"]
    if not (port.isdecimal() and 0 < int(port) < 65536):
        return "the port in DATABASE_URL is not a number from 1 to 65535"
    try:
        psycopg.connect(
            host=database["HOST"],
            port=port,
            dbname=database["NAME"],
            user=database["USER"],
            password=database["PASSWORD"],
            connect_timeout=5,
        ).close()
    except Exception as error:  # any of them can quote a value
        for words, reason in REASONS:
            if words in str(error):
                return reason
        return f"{type(error).__name__}, see the log of the database"
    return ""


if __name__ == "__main__":
    problem = find_problem(os.environ.get("DATABASE_URL"))
    if problem:
        sys.exit(f"  Not yet: {problem}")
