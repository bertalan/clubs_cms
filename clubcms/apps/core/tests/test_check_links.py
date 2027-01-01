"""Tests for scripts/check_links.py, the documentation link check of ci.sh."""

import io
import subprocess
import sys
import tarfile
from pathlib import Path

import pytest
from django.conf import settings

SCRIPTS = Path(settings.BASE_DIR) / "scripts"


def run(files, script="check_links.py"):
    """Run a script on a tar archive with these files, as ci.sh does."""
    archive = io.BytesIO()
    with tarfile.open(fileobj=archive, mode="w") as tar:
        for name, text in files.items():
            data = text.encode()
            info = tarfile.TarInfo(name)
            info.size = len(data)
            tar.addfile(info, io.BytesIO(data))
    return subprocess.run(
        [sys.executable, str(SCRIPTS / script)],
        input=archive.getvalue(),
        capture_output=True,
        timeout=60,
    )


def problems(files):
    """The lines the script prints for broken links."""
    result = run(files)
    lines = result.stdout.decode().splitlines()
    assert result.returncode == (1 if lines else 0), result.stderr.decode()
    return lines


@pytest.mark.parametrize(
    "link",
    [
        "[a](docs/a.md)",
        "[a](./docs/a.md)",
        "[a](/docs/a.md)",
        '[a](docs/a.md "Title")',
        "[a](<docs/with space.md>)",
        "[a](docs/with%20space.md)",
        "[folder](docs/) and [folder](docs)",
        "[code](clubcms/manage.py#L10)",
        "[![badge](docs/logo.png)](docs/a.md)",
        "[a][ref]\n\n[ref]: docs/a.md",
        "[web](https://example.com/x) [mail](mailto:a@example.com) [x](//example.com)",
        "[top](#title) [other](docs/a.md#the-second-one)",
    ],
)
def test_good_links_pass(link):
    files = {
        "README.md": f"# Title\n\n{link}\n",
        "docs/a.md": "# A\n\n## The second one\n",
        "docs/with space.md": "# Space\n",
        "docs/logo.png": "",
        "clubcms/manage.py": "",
    }
    assert problems(files) == []


@pytest.mark.parametrize(
    "link, target",
    [
        ("[a](docs/missing.md)", "docs/missing.md"),
        ("![a](docs/missing.png)", "docs/missing.png"),
        ("[![a](docs/missing.png)](docs/a.md)", "docs/missing.png"),
        ("[a][ref]\n\n[ref]: docs/missing.md", "docs/missing.md"),
        ("[a](../outside.md)", "../outside.md"),
        ("[a](docs/a.md#nope)", "docs/a.md#nope"),
        ("[a](#nope)", "#nope"),
        ("[a](docs/A.md)", "docs/A.md"),
    ],
)
def test_broken_links_fail(link, target):
    files = {"README.md": f"# Title\n\n{link}\n", "docs/a.md": "# A\n"}
    (line,) = problems(files)
    assert line.startswith("README.md:")
    assert target in line


def test_the_line_number_is_the_one_of_the_link():
    text = "# T\n\n```\n[x](missing.md)\n```\n\n[y](missing.md)\n"
    (line,) = problems({"README.md": text})
    assert line.startswith("README.md:7:")


def test_code_is_not_checked():
    text = "# T\n\n`[x](a.md)`\n\n~~~text\n[x](b.md)\n~~~\n\n```\n[x](c.md)\n```\n"
    assert problems({"README.md": text}) == []


def test_links_start_from_the_folder_of_their_file():
    files = {
        "README.md": "# T\n",
        "docs/features/x.md": "# X\n\n[up](../a.md) [bad](a.md)\n",
        "docs/a.md": "# A\n",
    }
    (line,) = problems(files)
    assert line.startswith("docs/features/x.md:3:")


def test_anchors_follow_the_github_rules():
    text = (
        "# T\n\n"
        "## 6. News & Articles\n\n## `ci.sh` and _more_\n\n## Same\n\n## Same\n\n"
        "## A [link](README.md)\n\n<a id=\"by-hand\"></a>\n\n"
        "```\n## Not a heading\n```\n\n"
        "[1](#6-news--articles) [2](#cish-and-more) [3](#same) [4](#same-1)\n"
        "[5](#a-link) [6](#by-hand)\n"
        "[7](#not-a-heading)\n"
    )
    (line,) = problems({"README.md": text})
    assert "#not-a-heading" in line


def test_other_markdown_files_are_not_checked():
    files = {
        "README.md": "# T\n",
        "clubcms/MANUAL.md": "[bad](missing.md)\n",
        "idea/theme_examples/README.md": "[bad](missing.md)\n",
    }
    (line,) = problems(files)
    assert line.startswith("clubcms/MANUAL.md:1:")


def test_an_archive_without_documentation_is_an_error():
    result = run({"clubcms/manage.py": ""})
    assert result.returncode not in (0, 1)
    assert b"README.md" in result.stderr
