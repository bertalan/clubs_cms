"""Two works with the same number would wait for each other without a reason."""

import re
from collections import Counter
from pathlib import Path

from django.conf import settings

from apps.core import locks

APPS = Path(settings.BASE_DIR) / "apps"
NUMBERS = {name: number for name, number in vars(locks).items() if name.isupper()}


def test_every_lock_has_a_number_of_its_own():
    assert {"BACKUP_START", "DEMO_UPLOAD"} <= set(NUMBERS)
    assert [number for number, times in Counter(NUMBERS.values()).items() if times > 1] == []


def test_the_numbers_are_all_in_one_file():
    """Next to the others, whoever adds one sees which are taken."""
    one_of_them = re.compile(rf"\b{str(min(NUMBERS.values()))[:-2]}\d\d\b")
    others = [
        str(path.relative_to(APPS))
        for path in APPS.glob("**/*.py")
        if path != Path(locks.__file__) and one_of_them.search(path.read_text())
    ]

    assert others == []
