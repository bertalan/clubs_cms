"""Values inside inline JavaScript are escaped for a JavaScript string.

An apostrophe, common in Italian and French, otherwise ends the string and
stops the whole script. The sources are checked, so no template is left out.
"""

import re
from pathlib import Path

import pytest
from django.conf import settings
from django.template import engines
from django.utils.translation import override

BASE = Path(settings.BASE_DIR)
TEMPLATES = [*BASE.glob("templates/**/*.html"), *BASE.glob("apps/*/templates/**/*.html")]

TAG = r"\{%.*?%\}|\{\{.*?\}\}"
SCRIPT = re.compile(r"<script\b(?![^>]*ld\+json)[^>]*>(.*?)</script>", re.S)
HANDLER = re.compile(rf'\son[a-z]+="((?:{TAG}|[^"])*)"', re.S)
# Already safe: escaped, or numbers printed without a decimal comma
ESCAPED = re.compile(
    r"\{% filter escapejs %\}.*?\{% endfilter %\}|\{\{[^}]*\|escapejs \}\}"
    r"|\{% localize off %\}.*?\{% endlocalize %\}|\{\{ block\.id \}\}",
    re.S,
)
PRINTED = re.compile(r"\{\{.*?\}\}|\{% (?:trans|translate|blocktrans|blocktranslate)\b.*?%\}")


def inline_scripts(source):
    return [m.group(1) for pattern in (SCRIPT, HANDLER) for m in pattern.finditer(source)]


def test_values_in_inline_scripts_are_escaped():
    unescaped = [
        f"{path.relative_to(BASE)}: {value}"
        for path in TEMPLATES
        for script in inline_scripts(path.read_text())
        for value in PRINTED.findall(ESCAPED.sub("", script))
    ]

    assert not unescaped, "\n".join(unescaped)


@pytest.mark.parametrize("language", [code for code, _ in settings.LANGUAGES])
def test_translated_strings_do_not_end_the_javascript_string(language):
    source = (BASE / "templates/website/blocks/hero_countdown_block.html").read_text()
    script = SCRIPT.search(source).group(1)

    with override(language):
        rendered = engines["django"].from_string("{% load i18n %}" + script).render()

    line = next(line for line in rendered.splitlines() if "innerHTML" in line)
    assert line.count("'") == 2
