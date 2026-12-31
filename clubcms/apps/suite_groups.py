"""
Splits the test suite in groups that run at the same time, each on its own machine.

``pytest apps/ --group 3/8`` collects everything and keeps the third of eight parts.
There is no list of files to keep up to date: a new one falls into a group by itself.
The machines do not talk to each other, so the parts depend only on the code.
"""

import re
from argparse import ArgumentTypeError

# Each of their tests loads the demo, which takes long: they go to different groups.
SLOW = {"apps/core/tests/test_demo_photos.py"}


def group(text):
    """Read "3/8"."""
    match = re.fullmatch(r"(\d+)/(\d+)", text)
    if match:
        number, total = map(int, match.groups())
        if 1 <= number <= total:
            return number, total
    raise ArgumentTypeError(f'"{text}" is not a group: write 3/8 for the third of eight')


def dealt(sizes, number, total):
    """The names of one group: the largest first, dealt like cards."""
    ranked = sorted(sizes, key=lambda name: (-sizes[name], name))
    return set(ranked[number - 1 :: total])


def keep(items, number, total):
    """Divide the collected tests in those of the group and the others."""
    names, sizes = {}, {}
    for item in items:
        name = item.nodeid.partition("::")[0]
        if name in SLOW:
            name, size = item.nodeid, float("inf")
        else:
            size = sizes.get(name) or item.path.read_text().count("def test_")
        names[item], sizes[name] = name, size

    chosen = dealt(sizes, number, total)
    return (
        [item for item in items if names[item] in chosen],
        [item for item in items if names[item] not in chosen],
    )
