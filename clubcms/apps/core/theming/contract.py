"""
The checks that a theme passes before anybody uses it.

``manifest`` has already checked names, formats and references. Here are the
contrast, the files of the folder and the rules for ``theme.css``. Three things
need the common stylesheet and are not checked yet: the names of the classes, the
sample pages and their width on a phone.
"""

from dataclasses import dataclass, field

from PIL import Image

from . import stylesheet
from .colour import TEXT_MINIMUM, TEXT_TARGET, UI_MINIMUM, contrast
from .manifest import FILE_NAME, Theme
from .tokens import TEXT_ON, UI_ON, fill

README = "README.md"
PREVIEW_SIZE = (1200, 750)
WOFF2 = b"wOF2"

# Colours that a club could choose. Each one is tried on the themes of its mode.
SAMPLE_SCHEMES = {
    "racing red": (
        "light",
        {
            "primary": "#B91C1C",
            "secondary": "#F59E0B",
            "accent": "#1E40AF",
            "surface": "#F9FAFB",
            "surface_alt": "#FFFFFF",
            "text_primary": "#111827",
            "text_muted": "#6B7280",
        },
    ),
    "pale brand": (
        "light",
        {
            "primary": "#FDE68A",
            "secondary": "#BBF7D0",
            "accent": "#FBCFE8",
            "surface": "#FFFFFF",
            "surface_alt": "#F5F5F4",
            "text_primary": "#1C1917",
            "text_muted": "#A8A29E",
        },
    ),
    "dark brand on dark": (
        "dark",
        {
            "primary": "#1E293B",
            "secondary": "#F59E0B",
            "accent": "#8B5CF6",
            "surface": "#0F172A",
            "surface_alt": "#1E293B",
            "text_primary": "#F1F5F9",
            "text_muted": "#94A3B8",
        },
    ),
    "light brand on dark": (
        "dark",
        {
            "primary": "#F8FAFC",
            "secondary": "#B91C1C",
            "accent": "#4C1D95",
            "surface": "#0F172A",
            "surface_alt": "#1E293B",
            "text_primary": "#F1F5F9",
            "text_muted": "#64748B",
        },
    ),
}


@dataclass(frozen=True)
class Pair:
    """Something to read or to see, on its background."""

    mode: str
    foreground: str
    background: str
    ratio: float
    minimum: float
    target: float

    def __str__(self):
        return f"{self.mode}: {self.foreground} on {self.background}"

    @property
    def shown_ratio(self):
        """Rounded down: 4.499 must not look like a good 4.5."""
        return f"{int(self.ratio * 100) / 100:.2f}"

    @property
    def fails(self):
        return self.ratio < self.minimum


@dataclass
class Report:
    pairs: list[Pair] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    # Failures of the old stylesheets, listed in the manifest.
    known: list[Pair] = field(default_factory=list)


def check(theme: Theme) -> Report:
    report = Report()
    _check_contrast(theme, report)
    _check_schemes(theme, report)
    _check_files(theme, report)
    return report


def contrast_pairs(theme: Theme, mode: str, scheme=None) -> list[Pair]:
    return pairs_of(theme, mode, theme.values(mode, scheme))


def pairs_of(theme: Theme, mode: str, values: dict[str, str]) -> list[Pair]:
    pairs = []
    for table, minimum in ((TEXT_ON, TEXT_MINIMUM), (UI_ON, UI_MINIMUM)):
        for name, backgrounds in table.items():
            for background in backgrounds:
                if name in values and background in values:
                    long_text = name == "text" and background in ("bg", "surface")
                    pairs.append(
                        Pair(
                            mode,
                            name,
                            background,
                            contrast(values[name], values[background]),
                            minimum,
                            TEXT_TARGET if long_text else minimum,
                        )
                    )
    for name, tone in theme.tones[mode].items():
        text, background = (
            fill(name, tone[part], values.__getitem__) for part in ("text", "bg")
        )
        ratio = contrast(text, background)
        pairs.append(
            Pair(mode, "text", f"tone {name}", ratio, TEXT_MINIMUM, TEXT_MINIMUM)
        )
    return pairs


def _check_contrast(theme, report):
    for mode in theme.modes:
        report.pairs += contrast_pairs(theme, mode)
    for pair in report.pairs:
        if pair.fails and str(pair) in theme.known_contrast:
            report.known.append(pair)
        elif pair.fails:
            report.errors.append(
                f"contrast, {pair}: {pair.shown_ratio}, needs {pair.minimum}"
            )
        elif pair.ratio < pair.target:
            report.notes.append(
                f"contrast, {pair}: {pair.shown_ratio}, {pair.target} is better"
            )
    for name in theme.known_contrast:
        if name not in map(str, report.known):
            report.errors.append(
                f"migration.known_contrast: remove {name!r}, it does not fail"
            )


def _check_schemes(theme, report):
    """The colours of a club must not make a page of this theme unreadable."""
    failed_before = {str(pair) for pair in report.pairs if pair.fails}
    for name, (mode, scheme) in SAMPLE_SCHEMES.items():
        if mode not in theme.modes:
            continue
        for pair in contrast_pairs(theme, mode, scheme):
            if pair.fails and str(pair) not in failed_before:
                report.errors.append(
                    f"contrast with the sample colours {name!r}, {pair}: "
                    f"{pair.shown_ratio}, needs {pair.minimum}"
                )


def _check_files(theme, report):
    listed = {
        name
        for value in theme.files.values()
        for name in (value if isinstance(value, list) else [value])
    }
    found = set()
    for path in sorted(theme.folder.rglob("*")):
        name = path.relative_to(theme.folder).as_posix()
        if path.is_symlink():
            report.errors.append(f"{name}: symbolic links are not allowed")
        elif path.is_file() and not path.name.startswith("."):
            found.add(name)
    for name in sorted(found - listed - {FILE_NAME, README}):
        report.errors.append(f"{name}: is not in [files]")
    for name in sorted(listed - found):
        report.errors.append(f"files: {name} does not exist")
    if README not in found:
        report.errors.append(f"{README}: is missing. Author, licence, idea of the look")
    if "preview" not in theme.files:
        report.notes.append("files.preview: is missing, 1200x750 in WebP")

    for role, value in theme.files.items():
        for name in value if isinstance(value, list) else [value]:
            if name in found:
                report.errors += [
                    f"{name}: {error}"
                    for error in _content_errors(theme, role, theme.folder / name)
                ]


def _content_errors(theme, role, path):
    if role == "preview":
        try:
            with Image.open(path) as image:
                if image.format != "WEBP" or image.size != PREVIEW_SIZE:
                    return ["must be a WebP image of 1200x750"]
        except (OSError, Image.DecompressionBombError):
            return ["is not an image"]
    elif role == "fonts":
        with path.open("rb") as file:
            if file.read(len(WOFF2)) != WOFF2:
                return ["is not a WOFF2 font"]
    elif role == "css":
        return stylesheet.errors(
            path.read_bytes(), theme.slug, theme.files.get("fonts", [])
        )
    return []
