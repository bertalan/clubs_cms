"""
Reads ``theme.toml``, contract 1.

The schema is closed: what is not listed here is an error, and every error names
the key. Nothing in this module needs the database or the settings.
"""

import re
import tomllib
from dataclasses import dataclass
from pathlib import Path

from . import tokens

CONTRACT = 1
FILE_NAME = "theme.toml"
MAX_BYTES = 32 * 1024
MAX_LENGTH = 200

MODES = ("light", "dark")
LANGUAGES = ("en", "it", "de", "fr", "es")
TOP_LEVEL = (
    "contract",
    "slug",
    "version",
    "author",
    "license",
    "modes",
    "label",
    "description",
    "files",
    "tokens",
    "scheme",
    "variants",
    "tones",
    "slots",
    "extra",
    "migration",
)
# The first value is the default.
VARIANTS = {
    "nav": ("sticky", "fixed", "static"),
    "hero": ("band", "band-start", "full", "boxed"),
    "page-header": ("band", "image", "boxed"),
    "section-head": ("center", "line", "eyebrow"),
    "section-edge": ("flat", "slant"),
    "stats": ("band", "cards"),
    "events": ("cards", "side", "rows", "rows-large", "agenda"),
    "gallery": ("grid", "mosaic", "masonry"),
}
BUILT_IN_TONES = ("page", "surface", "brand")
LIST_SLOTS = ("stats", "cards")
SLOTS = (
    *LIST_SLOTS,
    "newsletter",
    "cta",
    "header",
    "header-about",
    "header-events",
    "header-gallery",
    "header-contact",
)
# Role of the theme: field of ColorScheme that replaces it.
SCHEME = {"brand": "primary", "action": "secondary", "accent": "accent"}
SCHEME_FIELDS = ("primary", "secondary", "accent")
# Role of a file: extension, and whether the role takes a list.
FILES = {
    "preview": (".webp", False),
    "css": (".css", False),
    "fonts": (".woff2", True),
    "preload": (".woff2", True),
    "licenses": (".txt", True),
}
# "core" pages use the common stylesheet and the tokens, "legacy" pages the old CSS.
STACKS = ("core", "legacy")

SLUG = re.compile(r"[a-z][a-z0-9-]{1,19}")
NAME = re.compile(r"[a-z][a-z0-9-]{0,29}")
VERSION = re.compile(r"[0-9]{1,5}\.[0-9]{1,5}\.[0-9]{1,5}")
FILE_PATH = re.compile(r"(?:[A-Za-z0-9][\w.-]*/){0,2}[A-Za-z0-9][\w.-]*", re.ASCII)


class ManifestError(Exception):
    """The manifest cannot be used. ``errors`` has one line for each problem."""

    def __init__(self, errors):
        super().__init__("; ".join(errors))
        self.errors = list(errors)


@dataclass(frozen=True)
class Theme:
    folder: Path
    source: dict  # theme.toml as it was read
    slug: str
    version: str
    author: str
    license: str
    modes: tuple[str, ...]
    label: dict[str, str]
    description: dict[str, str]
    files: dict[str, str | list[str]]
    tokens: dict[str, dict[str, str]]  # by mode, as written, with the defaults
    scheme: dict[str, str]
    variants: dict[str, str]
    tones: dict[str, dict[str, dict[str, str]]]
    slots: dict[str, str | list[str]]
    extra: dict[str, str]
    stack: str
    legacy_css: str
    known_contrast: tuple[str, ...]

    def values(self, mode: str, scheme: dict[str, str] | None = None):
        """Every token of a mode, resolved. ``scheme`` has the colours of a club."""
        if scheme:
            return tokens.with_scheme(self.tokens[mode], self.scheme, scheme)
        return tokens.resolve(self.tokens[mode])[0]

    def shown(self, mode: str, scheme: dict[str, str]):
        """
        The values that the pages show now, to warn about them.

        The old stylesheets correct what is written with or on the colours of the club:
        see ``ActiveTheme.scheme_css``. Only its two texts stay as they are.
        """
        values = self.values(mode, scheme)
        if self.stack != "legacy":
            return values
        club = tokens.scheme_tokens(self.scheme, scheme)
        return values | {name: club[name] for name in ("text", "text-muted") if name in club}


def load(folder: Path) -> Theme:
    """The theme in a folder. Raises ``ManifestError``, and nothing else."""
    try:
        data = _read(folder)
    except ManifestError:
        raise
    except (OSError, ValueError, RecursionError) as error:
        # ValueError: wrong TOML or a file that is not UTF-8.
        reason = str(error) or type(error).__name__
        raise ManifestError([f"cannot be read: {reason}"]) from error
    return parse(data, folder)


def parse(data: dict, folder: Path) -> Theme:
    return _Parser(data, folder).theme()


def _read(folder):
    path = folder / FILE_NAME
    if folder.is_symlink() or path.is_symlink():
        raise ManifestError(["symbolic links are not allowed"])
    if not path.is_file():
        raise ManifestError(["the file is missing"])
    with path.open("rb") as file:
        content = file.read(MAX_BYTES + 1)
    if len(content) > MAX_BYTES:
        raise ManifestError([f"larger than {MAX_BYTES // 1024} KB"])
    return tomllib.loads(content.decode())


class _Parser:
    """Collects all the errors, so that an author can fix them in one go."""

    def __init__(self, data, folder):
        self.data = data
        self.folder = folder
        self.errors = []

    def fail(self, key, message):
        error = f"{key}: {message}"
        if not error.isprintable():
            error = repr(error)
        if error not in self.errors:
            self.errors.append(error)

    # -- Building blocks ----------------------------------------------------

    def known(self, table, allowed, where=""):
        """Refuse the keys that are not in the list."""
        for key in table:
            if key not in allowed:
                self.fail(f"{where}{key}"[:80], "unknown name")

    def table(self, parent, key, where=""):
        value = parent.get(key, {})
        if isinstance(value, dict):
            return value
        self.fail(f"{where}{key}", "must be a table")
        return {}

    def text(self, value, key, required=False):
        """A short text, or an empty one after an error."""
        if value is None and not required:
            return ""
        if value is None or value == "":
            self.fail(key, "is required")
        elif not isinstance(value, str):
            self.fail(key, "must be text in quotes")
        elif len(value) > MAX_LENGTH or not value.isprintable():
            self.fail(key, f"must be one line of {MAX_LENGTH} characters at most")
        else:
            return value
        return ""

    def choice(self, value, key, allowed):
        if isinstance(value, str) and value in allowed:
            return value
        self.fail(key, f"must be one of {', '.join(allowed)}")
        return allowed[0]

    def texts(self, value, key):
        """A list of short texts."""
        if not isinstance(value, list):
            self.fail(key, "must be a list")
            return []
        return [text for text in (self.text(item, key, True) for item in value) if text]

    # -- Sections -----------------------------------------------------------

    def theme(self):
        data = self.data
        self.known(data, TOP_LEVEL)
        # type() because True == 1 in Python.
        if type(data.get("contract")) is not int or data["contract"] != CONTRACT:
            self.fail("contract", f"must be {CONTRACT}")
        slug = self.slug()
        version = self.text(data.get("version"), "version", True)
        if version and not VERSION.fullmatch(version):
            self.fail("version", "must look like 1.0.0")
        modes = self.modes()
        by_mode = {mode: self.mode_tokens(mode) for mode in modes}
        values = {}
        for mode, raw in by_mode.items():
            values[mode], errors = tokens.resolve(raw)
            for name, message in errors.items():
                # A default fails only with the token that it refers to.
                if raw[name] != tokens.DEFAULT_COLOURS.get(name):
                    self.fail(self.token_key(name, mode), message)
        tones = self.tones(modes, values)
        theme = Theme(
            folder=self.folder,
            source=data,
            slug=slug,
            version=version,
            author=self.text(data.get("author"), "author", True),
            license=self.text(data.get("license"), "license", True),
            modes=modes,
            label=self.translations("label"),
            description=self.translations("description"),
            files=self.files(),
            tokens=by_mode,
            scheme=self.scheme(),
            variants=self.variants(),
            tones=tones,
            slots=self.slots(tones),
            extra=self.extra(values),
            **self.migration(slug),
        )
        if self.errors:
            raise ManifestError(self.errors)
        return theme

    def slug(self):
        slug = self.text(self.data.get("slug"), "slug", True)
        if slug and not SLUG.fullmatch(slug):
            self.fail("slug", 'use a-z, 0-9 and "-", 2 to 20 characters')
        elif slug and slug != self.folder.name:
            self.fail("slug", f'must be the name of the folder, "{self.folder.name}"')
        return slug

    def modes(self):
        modes = self.data.get("modes")
        if (
            not isinstance(modes, list)
            or not modes
            or any(mode not in MODES for mode in modes)
            or len(modes) != len(set(modes))
        ):
            self.fail("modes", 'must list "light", "dark" or both')
            return ()
        return tuple(modes)

    def translations(self, key):
        table = self.table(self.data, key)
        self.known(table, LANGUAGES, f"{key}.")
        self.text(table.get("en"), f"{key}.en", True)
        return {
            language: self.text(table[language], f"{key}.{language}", True)
            for language in LANGUAGES
            if language in table
        }

    def token_key(self, name, mode):
        return f"tokens.{name}" if name in tokens.SHARED else f"tokens.{mode}.{name}"

    def mode_tokens(self, mode):
        """Defaults, common values and colours of one mode, as written."""
        table = self.table(self.data, "tokens")
        shared = {k: v for k, v in table.items() if k not in MODES}
        colours = self.table(table, mode, "tokens.")
        self.known(shared, tokens.SHARED, "tokens.")
        self.known(colours, tokens.COLOURS, f"tokens.{mode}.")
        for other in MODES:
            if other in table and other not in self.data["modes"]:
                self.fail(f"tokens.{other}", f'"{other}" is not in modes')
        for name in tokens.REQUIRED_SHARED:
            if name not in shared:
                self.fail(f"tokens.{name}", "is required")
        for name in tokens.REQUIRED_COLOURS:
            if name not in colours:
                self.fail(f"tokens.{mode}.{name}", "is required")
        raw = {
            name: self.text(value, self.token_key(name, mode), True)
            for name, value in {**shared, **colours}.items()
            if name in tokens.SHARED or name in tokens.COLOURS
        }
        return {**tokens.DEFAULT_COLOURS, **{k: v for k, v in raw.items() if v}}

    def filled(self, value, key, values, formats):
        """A value outside the list of tokens. It may refer to them."""
        text = self.text(value, key, True)
        if not text:
            return ""
        try:
            text = tokens.fill(key, text, values.__getitem__)
        except tokens.TokenError as error:
            self.fail(key, str(error))
            return ""
        if not any(pattern.fullmatch(text) for pattern in formats):
            self.fail(key, f"invalid value {text[:60]!r}")
        return text

    def tones(self, modes, values):
        table = self.table(self.data, "tones")
        self.known(table, modes, "tones.")
        tones = {}
        for mode in modes:
            tones[mode] = {}
            for name, tone in self.table(table, mode, "tones.").items():
                key = f"tones.{mode}.{name}"[:80]
                if name in BUILT_IN_TONES or not NAME.fullmatch(name):
                    self.fail(key, "is not a free name")
                elif not isinstance(tone, dict) or set(tone) != {"bg", "text"}:
                    self.fail(key, "needs bg and text, and nothing else")
                else:
                    for part, value in tone.items():
                        self.filled(value, f"{key}.{part}", values[mode], [tokens.COLOUR])
                    tones[mode][name] = tone
        return tones

    def slots(self, tones):
        table = self.table(self.data, "slots")
        self.known(table, SLOTS, "slots.")
        for slot, value in table.items():
            key = f"slots.{slot}"[:80]
            if isinstance(value, list) and slot not in LIST_SLOTS:
                self.fail(key, "takes one tone, not a list")
                continue
            names = self.texts(value if isinstance(value, list) else [value], key)
            if not names:
                self.fail(key, "is required")
            for mode, own in tones.items():
                for name in names:
                    if name not in BUILT_IN_TONES and name not in own:
                        self.fail(key, f'no tone is called "{name[:30]}" in {mode} mode')
        return table

    def scheme(self):
        table = self.table(self.data, "scheme")
        self.known(table, SCHEME, "scheme.")
        return {
            role: self.choice(table.get(role, default), f"scheme.{role}", SCHEME_FIELDS)
            for role, default in SCHEME.items()
        }

    def variants(self):
        table = self.table(self.data, "variants")
        self.known(table, VARIANTS, "variants.")
        return {
            name: self.choice(table.get(name, allowed[0]), f"variants.{name}", allowed)
            for name, allowed in VARIANTS.items()
        }

    def extra(self, values):
        """Values for the theme.css of the theme only."""
        table = self.table(self.data, "extra")
        for name, value in table.items():
            key = f"extra.{name}"[:80]
            if not NAME.fullmatch(name):
                self.fail(key, 'use a-z, 0-9 and "-", 30 characters at most')
            for own in values.values():
                self.filled(value, key, own, tokens.EXTRA_FORMATS)
        return table

    def files(self):
        """The manifest names the files. The code decides where they go."""
        table = self.table(self.data, "files")
        self.known(table, FILES, "files.")
        taken, fonts = set(), []
        for role, (extension, is_list) in FILES.items():
            if role not in table:
                continue
            key = f"files.{role}"
            if isinstance(table[role], list) != is_list:
                self.fail(key, "must be a list" if is_list else "must be one name")
                continue
            names = self.texts(table[role] if is_list else [table[role]], key)
            if role == "fonts":
                fonts = names
            for name in names:
                if not FILE_PATH.fullmatch(name) or not name.endswith(extension):
                    self.fail(key, f"{name!r} is not a {extension} file of the theme")
                elif role == "preload":
                    if name not in fonts:
                        self.fail(key, f"{name!r} is not in files.fonts")
                else:
                    base = name.rpartition("/")[2].lower()
                    if base in taken:
                        self.fail(key, f"two files are called {base!r}")
                    taken.add(base)
        if fonts and not table.get("licenses"):
            self.fail("files.licenses", "is required with files.fonts")
        return table

    def migration(self, slug):
        """The way back for the themes older than the contract."""
        table = self.table(self.data, "migration")
        self.known(table, ("stack", "legacy_css", "known_contrast"), "migration.")
        stack = self.choice(table.get("stack", "core"), "migration.stack", STACKS)
        css = self.text(table.get("legacy_css"), "migration.legacy_css")
        known = self.texts(table.get("known_contrast", []), "migration.known_contrast")
        if (css or stack == "legacy") and not re.fullmatch(
            rf"css/themes/{re.escape(slug)}/[a-z0-9-]+\.css", css
        ):
            self.fail(
                "migration.legacy_css", f"must be a file in css/themes/{slug or '<slug>'}/"
            )
        if stack != "legacy" and known:
            self.fail("migration.known_contrast", "is only for legacy themes")
        return {"stack": stack, "legacy_css": css, "known_contrast": tuple(known)}
