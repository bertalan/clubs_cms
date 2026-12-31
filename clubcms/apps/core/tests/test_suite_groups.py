"""Splitting the suite in groups for GitHub never leaves a test out."""

import re
import subprocess
import sys
from argparse import ArgumentTypeError
from pathlib import Path

import pytest

from apps.suite_groups import SLOW, dealt, group

BASE_DIR = Path(__file__).resolve().parents[3]
FILES = sorted(
    path.relative_to(BASE_DIR).as_posix() for path in BASE_DIR.glob("apps/**/test_*.py")
)


@pytest.mark.parametrize("total", range(1, 13))
def test_every_file_is_in_one_group(total):
    # A file that nobody has listed anywhere falls into a group by itself.
    sizes = {name: number % 7 for number, name in enumerate([*FILES, "apps/new/test_new.py"])}

    groups = [dealt(sizes, number, total) for number in range(1, total + 1)]

    assert sorted(name for names in groups for name in names) == sorted(sizes)
    assert max(map(len, groups)) - min(map(len, groups)) <= 1


def test_the_files_split_by_test_exist():
    assert SLOW <= set(FILES)


def test_groups_share_what_pytest_collects():
    slow = min(SLOW)
    paths = ["apps/places", slow]

    def collected(*options):
        result = subprocess.run(
            [sys.executable, "-m", "pytest", *paths, *options]
            + ["--collect-only", "-q", "-p", "no:cacheprovider"],
            cwd=BASE_DIR, capture_output=True, text=True, timeout=120,
        )  # fmt: skip
        assert result.returncode == 0, result.stdout + result.stderr
        return sorted(line for line in result.stdout.splitlines() if re.match(r"apps/.*::", line))

    everything = collected()
    groups = [collected(f"--group={number}/2") for number in (1, 2)]

    assert sorted(groups[0] + groups[1]) == everything
    for tests in groups:
        assert any(name.startswith(slow) for name in tests)


@pytest.mark.parametrize("text", ["0/8", "9/8", "3", "3/", "a/b", "-1/8", "1/0", ""])
def test_a_wrong_group_is_an_error(text):
    with pytest.raises(ArgumentTypeError):
        group(text)


def test_a_right_group():
    assert group("3/8") == (3, 8)
