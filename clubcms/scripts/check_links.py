#!/usr/bin/env python3
"""
Fail on broken relative links in the documentation.

Reads a tar archive of the repository from stdin, because the web container
mounts only clubcms/ and cannot see README.md or docs/. ci.sh sends the files
tracked by git; to run the check alone, from the repository root:

    git ls-files -z | COPYFILE_DISABLE=1 tar --null -T - -cf - |
        python3 clubcms/scripts/check_links.py

Prints one line for each broken link. Exit code: 0 no broken links, 1 broken
links, 2 no documentation in the archive.
"""

import posixpath
import re
import sys
import tarfile
from urllib.parse import unquote

CHECKED = re.compile(r"(README|INSTALL|SECURITY|clubcms/(MANUAL|themes/README)|docs/.+)\.md")

FENCE = re.compile(r" {0,3}(`{3,}|~{3,})")
INLINE_CODE = re.compile(r"(`+)(?!`).+?(?<!`)\1(?!`)")
# The end of [text](target "title"), so that an image inside a link counts too.
INLINE_LINK = re.compile(
    r"\]\(\s*(?:<([^>]*)>|((?:[^\s()]|\([^\s()]*\))+))(?:\s+[\"'][^)]*)?\s*\)"
)
REFERENCE = re.compile(r" {0,3}\[[^\]]+\]:\s*(?:<([^>]*)>|(\S+))")
EXTERNAL = re.compile(r"[a-z][a-z0-9+.-]*:|//", re.IGNORECASE)

HEADING = re.compile(r" {0,3}#{1,6}\s+(.*?)\s*#*\s*$")
HTML_ANCHOR = re.compile(r"<a\s[^>]*\b(?:id|name)=[\"']([^\"']+)", re.IGNORECASE)


def text_lines(text):
    """The numbered lines outside the fenced code blocks."""
    fence = None
    for number, line in enumerate(text.splitlines(), 1):
        mark = FENCE.match(line)
        if fence:
            if mark and mark[1].startswith(fence) and not line.strip(" `~"):
                fence = None
        elif mark:
            fence = mark[1]
        else:
            yield number, line


def slug(heading):
    """The anchor GitHub gives to a heading."""
    heading = re.sub(r"!?\[([^\]]*)\]\([^)]*\)", r"\1", heading)
    heading = re.sub(r"(?<!\w)_(.+?)_(?!\w)", r"\1", heading)
    return re.sub(r"[^\w\- ]", "", heading.lower()).replace(" ", "-")


def anchors(text):
    """Every anchor of a Markdown file. Repeated headings get -1, -2, ..."""
    found, count = set(), {}
    for _, line in text_lines(text):
        found.update(HTML_ANCHOR.findall(line))
        if heading := HEADING.match(line):
            name = slug(heading[1])
            repeated = count.get(name, 0)
            count[name] = repeated + 1
            found.add(f"{name}-{repeated}" if repeated else name)
    return found


def links(text):
    """The relative links of a Markdown file, with their line numbers."""
    for number, line in text_lines(text):
        line = INLINE_CODE.sub("", line)
        matches = [*INLINE_LINK.finditer(line), *REFERENCE.finditer(line)]
        for match in matches:
            target = match[1] or match[2]
            if target and not EXTERNAL.match(target):
                yield number, target


def problem(source, target, paths, documents):
    """What is wrong with a link, or None."""
    path, _, anchor = unquote(target).partition("#")
    if path.startswith("/"):
        path = path.lstrip("/") or "."
    elif path:
        path = posixpath.join(posixpath.dirname(source), path)
    else:
        path = source
    path = posixpath.normpath(path)
    if path not in paths:
        return "no such file in git"
    if anchor and path in documents and anchor not in anchors(documents[path]):
        return "no such heading"
    return None


def read_archive(stream):
    """Every path of the archive, folders included, and the text of the .md files."""
    paths, documents = {"."}, {}
    with tarfile.open(fileobj=stream, mode="r|") as archive:
        for member in archive:
            path = posixpath.normpath(member.name)
            if path.endswith(".md") and member.isfile():
                documents[path] = archive.extractfile(member).read().decode()
            while path not in paths:
                paths.add(path)
                path = posixpath.dirname(path) or "."
    return paths, documents


def main():
    paths, documents = read_archive(sys.stdin.buffer)
    if "README.md" not in documents:
        print("README.md is not in the archive on stdin", file=sys.stderr)
        return 2

    broken = 0
    for source in sorted(filter(CHECKED.fullmatch, documents)):
        for number, target in links(documents[source]):
            if reason := problem(source, target, paths, documents):
                print(f"{source}:{number}: {target} ({reason})")
                broken += 1
    return 1 if broken else 0


if __name__ == "__main__":
    sys.exit(main())
