"""scripts/check_commands.py: the documents use dev.sh, which works with both engines."""

from pathlib import Path

import pytest
from django.conf import settings

from .test_check_links import run

SCRIPT = "check_commands.py"


def problems(files):
    """The lines the script prints for commands of one engine."""
    result = run(files, SCRIPT)
    lines = result.stdout.decode().splitlines()
    assert result.returncode == (1 if lines else 0), result.stderr.decode()
    return lines


@pytest.mark.parametrize(
    "command",
    [
        "docker compose up -d",
        "docker compose exec web python manage.py migrate",
        "docker compose -f clubcms/docker-compose.yml exec web pytest",
        "docker-compose logs web",
        "docker exec -it clubcms-web-1 sh",
        "container exec clubcms-web ls",
        "container logs -f clubcms-web",
        "bash scripts/apple-container.sh manage check",
    ],
)
def test_commands_of_one_engine_fail(command):
    (line,) = problems({"README.md": f"# T\n\n```bash\n{command}\n```\n"})
    assert line.startswith("README.md:4:")
    (line,) = problems({"README.md": "# T\n", "docs/a.md": f"Run `{command}` first.\n"})
    assert line.startswith("docs/a.md:1:")


@pytest.mark.parametrize(
    "text",
    [
        "```bash\nbash scripts/dev.sh up\nbash clubcms/scripts/dev.sh test apps/ -q\n```",
        "```bash\ndocker compose -f docker-compose.prod.yml up -d\n```",
        "Production needs `docker compose`; Apple `container` runs the rest.",
        "The web container runs the migrations. Then docker compose up is prose.",
        "[`scripts/apple-container.sh`](clubcms/scripts/apple-container.sh) needs `jq`.",
    ],
)
def test_other_text_passes(text):
    assert problems({"README.md": f"# T\n\n{text}\n"}) == []


def test_only_the_section_of_native_commands_may_have_them():
    table = "### Native commands\n\n| Start | `docker compose up -d` |\n"
    assert problems({"README.md": "# T\n", "INSTALL.md": table}) == []

    after = f"{table}\n## Demo\n\n`docker compose logs web`\n"
    (line,) = problems({"README.md": "# T\n", "INSTALL.md": after})
    assert line.startswith("INSTALL.md:7:")


def test_the_manual_works_with_both_engines():
    # ci.sh checks the other documents too: this container sees only clubcms/.
    manual = (Path(settings.BASE_DIR) / "MANUAL.md").read_text()
    assert "bash scripts/dev.sh manage" in manual
    assert problems({"README.md": "# T\n", "clubcms/MANUAL.md": manual}) == []


def test_an_archive_without_documentation_is_an_error():
    assert run({"clubcms/manage.py": ""}, SCRIPT).returncode == 2
