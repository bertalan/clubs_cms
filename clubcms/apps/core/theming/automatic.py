"""
The stylesheets of a site that is light or dark like the device of each visitor.

The dark rules of a theme start with ``.dark-mode``, a class that the server writes on
the page. When the choice is of the device the server does not know it, and the same
rules must ask with ``prefers-color-scheme``. Nobody writes them twice: from
``css/base.css`` the code here makes ``css/base.auto.css``, which has every rule in the
same place, and the dark ones under that question. It exists only for the development
server and for ``collectstatic``, which find it through ``AutomaticStylesheets``.

A dark rule can have a shape that is right in CSS and that this code cannot write again.
It says so with ``CannotFollow``, and a site with that theme stays light on every device.
"""

import logging
import re
from functools import cached_property
from pathlib import Path
from tempfile import NamedTemporaryFile, TemporaryDirectory

from django.contrib.staticfiles import finders
from django.core.checks import Warning
from django.core.files.storage import FileSystemStorage

logger = logging.getLogger(__name__)

DARK = "(prefers-color-scheme: dark)"
# Everybody else, also the browsers that do not know the question.
LIGHT = f"not all and {DARK}"

SUFFIX = ".auto.css"
# The stylesheets with rules for the dark version.
SOURCE = re.compile(r"css/(?:base|themes/.+)(?<!\.auto)\.css")

# Where a sign of CSS is only text: a comment, quotes, an address, an escape.
TEXT = re.compile(
    r"""/\*.*?\*/|"(?:[^"\\]|\\.)*"|'(?:[^'\\]|\\.)*'|\burl\(\s*[^"'\s)][^)]*\)|\\.""",
    re.DOTALL,
)
# What stands for a text while the rules are read. CSS cannot have this character.
KEPT = re.compile(r"\0(\d+)\0")
RULE = re.compile(r"([^{};]+)(\{[^{}]*\})")
# What comes before each block, and the first brace inside it.
BLOCK = re.compile(r"([^{};]+)\{(?=[^{}]*([{}]?))")
PAIR = re.compile(r"\([^()]*\)")

# Not the start of a longer name, such as .dark-mode-toggle.
CLASS = re.compile(r"\.dark-mode(?![\w\0-])")
ATTRIBUTE = re.compile(r"\[\s*class\b[^\]]*dark-mode(?![\w-])")
ONLY_LIGHT = re.compile(r"\s*(?:html|:root)[^\s>+~,()]*:not\(\s*\.dark-mode\s*\)")


class CannotFollow(ValueError):
    """A dark rule has a shape that the code here cannot write again."""


def automatic(stylesheet: str) -> str:
    """The name of the automatic version of a stylesheet."""
    return stylesheet.removesuffix(".css") + SUFFIX if stylesheet else ""


def follow_device(css: str) -> str:
    """The same rules: the device decides if the dark ones count."""
    kept = []

    def keep(text):
        if text[0].startswith("/*"):
            return ""
        kept.append(text[0])
        return f"\0{len(kept) - 1}\0"

    def with_texts(css):
        return KEPT.sub(lambda place: kept[int(place[1])], css)

    css = TEXT.sub(keep, css)
    for prelude, brace in BLOCK.findall(css):
        shown = " ".join(with_texts(prelude).split())
        if ATTRIBUTE.search(shown):
            problem = "write the class as .dark-mode"
        elif CLASS.search(prelude):
            problem = _problem(prelude, brace)
        else:
            continue
        if problem:
            raise CannotFollow(f"“{shown[:120]}”: {problem}")
    return with_texts(RULE.sub(_ask_the_device, css))


def problem_of(stylesheet: str) -> str:
    """Why a stylesheet cannot follow the device, or empty."""
    file = finders.find(stylesheet) if stylesheet else None
    try:
        if file:
            follow_device(Path(file).read_text())
    except CannotFollow as error:
        return str(error)
    return ""


def _problem(prelude, brace):
    if prelude.lstrip().startswith("@"):
        return ".dark-mode cannot be in an @ rule"
    if brace == "{":
        return "a dark rule cannot have other rules inside"
    if not brace:
        return "the closing brace is missing"
    for selector in _split(prelude):
        rest = ONLY_LIGHT.sub("", selector, count=1)
        outside = rest
        while PAIR.search(outside):
            outside = PAIR.sub("", outside)
        if len(CLASS.findall(rest)) > len(CLASS.findall(outside)):
            return (
                "in parentheses .dark-mode can only be in html:not(.dark-mode), "
                "at the start of the selector"
            )
    return ""


def _split(selectors):
    """At the commas that are outside the parentheses."""
    found, depth = [""], 0
    for sign in selectors:
        depth += (sign == "(") - (sign == ")")
        if sign == "," and not depth:
            found.append("")
        else:
            found[-1] += sign
    return found


def _ask_the_device(rule):
    selectors, declarations = rule.groups()
    if not CLASS.search(selectors):
        return rule[0]
    always, dark, light = [], [], []
    for selector in _split(selectors):
        if ONLY_LIGHT.match(selector):
            light.append(selector)
        elif CLASS.search(selector):
            # The page has no class here. This one counts as much as a class.
            dark.append(CLASS.sub(":root", selector))
        else:
            always.append(selector)
    parts = [f"{','.join(always)}{declarations}"] if always else []
    for question, group in ((DARK, dark), (LIGHT, light)):
        if group:
            parts.append(f"@media {question} {{{','.join(group)}{declarations}}}")
    return "\n".join(parts)


class AutomaticStylesheets(finders.BaseFinder):
    """Finds the automatic versions as if they were files of the project."""

    @cached_property
    def folder(self):
        return TemporaryDirectory(prefix="clubcms-css-")

    @cached_property
    def storage(self):
        return FileSystemStorage(location=self.folder.name)

    def check(self, **kwargs):
        """Only a warning: it must not stop the release of a site that still works."""
        return [
            Warning(
                f"{name}: {problem}",
                hint=(
                    "See “Light, dark and automatic” in docs/themes.md. Until then a site "
                    "with this theme cannot follow the device."
                ),
                id="core.W005",
            )
            for name in self._sources([])
            if (problem := problem_of(name))
        ]

    def find(self, path, find_all=False):
        source = path.removesuffix(SUFFIX) + ".css"
        if not path.endswith(SUFFIX) or not SOURCE.fullmatch(source):
            return []
        file = finders.find(source)
        if not file:
            return []
        css = Path(file).read_text()
        try:
            css = follow_device(css)
        except CannotFollow as error:
            # The file must be there all the same: on a live site, a page that names a
            # file that collectstatic did not write is an error 500.
            logger.error("%s: %s", source, error)
        made = self._write(path, css)
        return [made] if find_all else made

    def list(self, ignore_patterns):
        for name in self._sources(ignore_patterns):
            path = automatic(name)
            if self.find(path):
                yield path, self.storage

    def _sources(self, ignore_patterns):
        others = [
            finder for finder in finders.get_finders() if not isinstance(finder, type(self))
        ]
        return sorted(
            {
                path
                for finder in others
                for path, _ in finder.list(ignore_patterns)
                if SOURCE.fullmatch(path)
            }
        )

    def _write(self, path, css):
        target = Path(self.storage.path(path))
        if not target.exists() or target.read_text() != css:
            target.parent.mkdir(parents=True, exist_ok=True)
            # In one step: another request may be reading it.
            with NamedTemporaryFile("w", dir=target.parent, delete=False) as draft:
                draft.write(css)
            Path(draft.name).replace(target)
        return str(target)
