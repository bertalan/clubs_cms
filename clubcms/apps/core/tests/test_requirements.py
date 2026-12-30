"""The lock files: what production installs, and what development adds to it."""

import ast
import sys
from importlib.metadata import packages_distributions
from pathlib import Path

import pytest
from django.conf import settings
from packaging.requirements import Requirement
from packaging.utils import canonicalize_name

BASE = Path(settings.BASE_DIR)


def lines(name):
    found = (BASE / name).read_text().splitlines()
    return [line for line in found if line and not line.startswith("#")]


def locked(name):
    """{package: version} of a lock file."""
    pairs = (line.split("==") for line in lines(name) if not line.startswith("-r"))
    return {canonicalize_name(package): version for package, version in pairs}


@pytest.mark.parametrize("name", ["requirements", "requirements-dev"])
def test_the_lock_has_what_is_asked(name):
    versions = locked(f"{name}.lock")
    for requirement in map(Requirement, lines(f"{name}.txt")):
        version = versions.get(canonicalize_name(requirement.name))
        assert version, f"{requirement} is not in {name}.lock: run scripts/lock.sh"
        assert requirement.specifier.contains(version), f"{requirement}, locked {version}"


def test_development_adds_to_production_and_repeats_nothing():
    assert lines("requirements-dev.lock")[0] == "-r requirements.lock"
    assert not set(locked("requirements.lock")) & set(locked("requirements-dev.lock"))
    assert {"pytest", "faker", "ruff", "django-debug-toolbar"} <= set(
        locked("requirements-dev.lock")
    )


def test_the_ci_looks_for_vulnerabilities_in_both_locks():
    """pip-audit does not open the file that requirements-dev.lock includes."""
    script = (BASE / "scripts/ci.sh").read_text()
    assert " pip-audit -r requirements.lock -r requirements-dev.lock " in script


def test_the_site_imports_only_production_packages():
    production = set(locked("requirements.lock"))
    distributions = packages_distributions()
    # The debug toolbar is optional: urls.py and dev.py do without it.
    known = sys.stdlib_module_names | {"apps", "clubcms", "debug_toolbar"}
    only_development = {"conftest.py", "factories.py"}
    for path in [*BASE.glob("apps/**/*.py"), *BASE.glob("clubcms/**/*.py")]:
        if "tests" in path.parts or path.name in only_development:
            continue
        for node in ast.walk(ast.parse(path.read_text())):
            if isinstance(node, ast.Import):
                names = [alias.name for alias in node.names]
            elif isinstance(node, ast.ImportFrom) and not node.level:
                names = [node.module]
            else:
                continue
            for module in {name.split(".")[0] for name in names} - known:
                packages = {canonicalize_name(d) for d in distributions.get(module, [])}
                assert packages & production, f"{path.relative_to(BASE)} imports {module}"


def test_each_compose_file_builds_its_own_image():
    dockerfile = (BASE / "Dockerfile").read_text()
    stages = [line.split()[-1] for line in dockerfile.splitlines() if line.startswith("FROM")]
    assert stages[-1] == "prod", "the image of a build that names no target"
    assert "requirements-dev" not in dockerfile.split("AS prod")[1]
    for name, target in (("docker-compose.yml", "dev"), ("docker-compose.prod.yml", "prod")):
        assert f"      target: {target}\n" in (BASE / name).read_text()
