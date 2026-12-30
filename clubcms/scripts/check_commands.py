#!/usr/bin/env python3
"""
Fail on development commands that work with one container engine only.

The documents use dev.sh, which works with Docker and with Apple `container`.
Two places may have the commands of an engine: the "Native commands" section and
every line about docker-compose.prod.yml, because production needs Docker.

Reads the same archive on stdin as check_links.py, and has the same exit codes.
"""

import re
import sys

from check_links import CHECKED, HEADING, INLINE_CODE, read_archive, text_lines

EXEMPT_HEADING = "Native commands"
SUBCOMMAND = r"(?:build|exec|images?|inspect|kill|logs|ls|ps|rm|run|start|stop|volume)\b"
ONE_ENGINE = re.compile(
    r"docker[ -]compose (?!-f docker-compose\.prod\.yml)[-a-z]"
    rf"|\bdocker {SUBCOMMAND}"
    rf"|\bcontainer {SUBCOMMAND}"
    r"|apple-container\.sh [a-z]"
)


def code_lines(text):
    """The numbered lines of code, in blocks or inside a sentence."""
    prose, exempt = dict(text_lines(text)), False
    for number, line in enumerate(text.splitlines(), 1):
        if number in prose:
            if heading := HEADING.match(line):
                exempt = heading[1] == EXEMPT_HEADING
            line = " ".join(match[0] for match in INLINE_CODE.finditer(line))
        if not exempt:
            yield number, line


def main():
    _, documents = read_archive(sys.stdin.buffer)
    if "README.md" not in documents:
        print("README.md is not in the archive on stdin", file=sys.stderr)
        return 2

    found = 0
    for source in sorted(filter(CHECKED.fullmatch, documents)):
        for number, code in code_lines(documents[source]):
            if ONE_ENGINE.search(code):
                print(f"{source}:{number}: {code.strip()} (use scripts/dev.sh)")
                found += 1
    return 1 if found else 0


if __name__ == "__main__":
    sys.exit(main())
