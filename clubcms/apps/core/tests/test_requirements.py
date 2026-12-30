"""requirements.txt (Docker, CI) and pyproject.toml must ask for the same packages."""

import tomllib
from pathlib import Path

from django.conf import settings


def test_requirements_match_pyproject():
    base = Path(settings.BASE_DIR)
    project = tomllib.loads((base / "pyproject.toml").read_text())["project"]
    declared = set(project["dependencies"])
    for name, packages in project["optional-dependencies"].items():
        if name != "all":  # Only groups the others.
            declared.update(packages)

    lines = (base / "requirements.txt").read_text().splitlines()
    assert {line for line in lines if line and not line.startswith("#")} == declared
