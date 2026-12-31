"""
The stylesheets of a site that is light or dark like the device of each visitor.

The dark rules of a theme start with ``.dark-mode``, a class that the server writes on
the page. When the choice is of the device the server does not know it, and the same
rules must ask with ``prefers-color-scheme``. Nobody writes them twice: from
``css/base.css`` the code here makes ``css/base.auto.css``, which has every rule in the
same place, and the dark ones under that question. It exists only for the development
server and for ``collectstatic``, which find it through ``AutomaticStylesheets``.
"""

import re
from functools import cached_property
from pathlib import Path
from tempfile import NamedTemporaryFile, TemporaryDirectory

from django.contrib.staticfiles import finders
from django.core.files.storage import FileSystemStorage

DARK = "(prefers-color-scheme: dark)"
# Everybody else, also the browsers that do not know the question.
LIGHT = f"not all and {DARK}"

SUFFIX = ".auto.css"
# The stylesheets with rules for the dark version.
SOURCE = re.compile(r"css/(?:base|themes/.+)(?<!\.auto)\.css")

COMMENT = re.compile(r"/\*.*?\*/", re.DOTALL)
RULE = re.compile(r"([^{};]+)(\{[^{}]*\})")
# Up to two pairs of parentheses, as in ``:is(.a, :not(.b, .c))``.
SELECTOR = re.compile(r"(?:[^,()]|\((?:[^()]|\([^()]*\))*\))+")


def automatic(stylesheet: str) -> str:
    """The name of the automatic version of a stylesheet."""
    return stylesheet.removesuffix(".css") + SUFFIX if stylesheet else ""


def follow_device(css: str) -> str:
    """The same rules: the device decides if the dark ones count."""
    return RULE.sub(_ask_the_device, COMMENT.sub("", css))


def _ask_the_device(rule):
    selectors, declarations = rule.groups()
    if ".dark-mode" not in selectors:
        return rule[0]
    always, dark, light = [], [], []
    for selector in SELECTOR.findall(selectors):
        if ":not(.dark-mode)" in selector:
            light.append(selector)
        elif ".dark-mode" in selector:
            # The page has no class here. This one counts as much as a class.
            dark.append(selector.replace(".dark-mode", ":root"))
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
        return []

    def find(self, path, find_all=False):
        source = path.removesuffix(SUFFIX) + ".css"
        if not path.endswith(SUFFIX) or not SOURCE.fullmatch(source):
            return []
        file = finders.find(source)
        if not file:
            return []
        made = self._write(path, follow_device(Path(file).read_text()))
        return [made] if find_all else made

    def list(self, ignore_patterns):
        others = [finder for finder in finders.get_finders() if finder is not self]
        names = {
            path
            for finder in others
            for path, _ in finder.list(ignore_patterns)
            if SOURCE.fullmatch(path)
        }
        for name in sorted(names):
            path = automatic(name)
            if self.find(path):
                yield path, self.storage

    def _write(self, path, css):
        target = Path(self.storage.path(path))
        if not target.exists() or target.read_text() != css:
            target.parent.mkdir(parents=True, exist_ok=True)
            # In one step: another request may be reading it.
            with NamedTemporaryFile("w", dir=target.parent, delete=False) as draft:
                draft.write(css)
            Path(draft.name).replace(target)
        return str(target)
