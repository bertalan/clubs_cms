"""The schema of theme.toml: closed, and with errors that name the key."""

import pytest

from apps.core.theming import manifest, tokens
from apps.core.theming.manifest import ManifestError, load
from apps.core.theming.resolver import STARTER

from .test_theme_tokens import HOSTILE


def errors(folder):
    with pytest.raises(ManifestError) as caught:
        load(folder)
    return caught.value.errors


def test_the_starter_is_valid():
    theme = load(STARTER)

    assert theme.modes == ("light",)
    assert theme.stack == "core"
    assert theme.scheme == {"brand": "primary", "action": "secondary", "accent": "accent"}
    assert theme.variants["nav"] == "sticky"
    assert theme.values("light")["nav-bg"] == "#1F3A5F"


def test_a_complete_manifest(make_theme):
    theme = load(
        make_theme(
            add="""
[files]
css      = "theme.css"
fonts    = ["fonts/a-400.woff2", "fonts/a-700.woff2"]
preload  = ["fonts/a-700.woff2"]
licenses = ["fonts/OFL.txt"]
[scheme]
action = "primary"
[variants]
events = "agenda"
[tones.light]
gold = { bg = "#D4A520", text = "{text}" }
[slots]
stats = "gold"
cards = ["gold", "brand"]
[extra]
line = "2px"
tint = "{accent}"
"""
        )
    )

    assert theme.scheme["action"] == "primary"
    assert theme.variants["events"] == "agenda"
    assert theme.slots == {"stats": "gold", "cards": ["gold", "brand"]}


@pytest.mark.parametrize(
    ("changes", "expected"),
    [
        ({"contract = 1": "contract = 2"}, "contract: must be 1"),
        ({"contract = 1": "contract = true"}, "contract: must be 1"),
        ({"contract = 1": ""}, "contract: must be 1"),
        ({'"1.0.0"': '"1"'}, "version: must look like 1.0.0"),
        ({'"1.0.0"': "1.0"}, "version: must be text in quotes"),
        ({'author   = "ClubCMS"': ""}, "author: is required"),
        ({'["light"]': '["dim"]'}, 'modes: must list "light", "dark" or both'),
        ({'["light"]': '"light"'}, 'modes: must list "light", "dark" or both'),
        ({'["light"]': '["light", "light"]'}, 'modes: must list "light", "dark" or both'),
        ({'["light"]': "[{}]"}, 'modes: must list "light", "dark" or both'),
        ({'["light"]': '["light", "dark"]'}, "tokens.dark.bg: is required"),
        ({'en = "Starter"': 'it = "Base"'}, "label.en: is required"),
        ({'en = "Starter"': 'en = "A"\nxx = "B"'}, "label.xx: unknown name"),
        ({'en = "Starter"': 'en = "A\\nB"'}, "label.en: must be one line of 200 characters at most"),
        ({'font-body    = "system-ui, sans-serif"': ""}, "tokens.font-body: is required"),
        ({'link          = "#1D4E89"\n': ""}, "tokens.light.link: is required"),
        ({'"#C46A1B"': '"red"'}, "tokens.light.accent: invalid value 'red'"),
        ({'"#C46A1B"': "5"}, "tokens.light.accent: must be text in quotes"),
        ({'"#C46A1B"': '"#C46A1B"\nlinks = "#000000"'}, "tokens.light.links: unknown name"),
        ({'"#C46A1B"': '"#C46A1B"\nmotion = "1ms"'}, "tokens.light.motion: unknown name"),
        ({'"{font-body}"': '"{font-body}"\nbg = "#FFFFFF"'}, "tokens.bg: unknown name"),
        ({'"{font-body}"': '"{bg}"'}, "tokens.font-heading: invalid value '#F7F7F5'"),
        ({'"{font-body}"': '"{font-heading}"'}, "tokens.font-heading: circular reference, font-heading > font-heading"),
    ],
)
def test_errors_name_the_key(make_theme, changes, expected):
    assert expected in errors(make_theme(changes=changes))


@pytest.mark.parametrize(
    ("add", "expected"),
    [
        ("[templates]\noverrides = []", "templates: unknown name"),
        ("[scheme]\nbrand = \"blue\"", "scheme.brand: must be one of primary, secondary, accent"),
        ("[scheme]\nlink = \"accent\"", "scheme.link: unknown name"),
        ("[variants]\nnav = \"floating\"", "variants.nav: must be one of sticky, fixed, static"),
        ("[variants]\nmenu = \"fixed\"", "variants.menu: unknown name"),
        ("[tones.dark]\ngold = {}", "tones.dark: unknown name"),
        ("[tones.light]\nbrand = { bg = \"#000000\", text = \"#FFFFFF\" }", "tones.light.brand: is not a free name"),
        ("[tones.light]\ngold = { bg = \"#D4A520\" }", "tones.light.gold: needs bg and text, and nothing else"),
        ("[slots]\nstats = \"gold\"", 'slots.stats: no tone is called "gold" in light mode'),
        ("[slots]\ncta = [\"brand\"]", "slots.cta: takes one tone, not a list"),
        ("[slots]\nmenu = \"brand\"", "slots.menu: unknown name"),
        ("[extra]\nline = \"2 px\"", "extra.line: invalid value '2 px'"),
        ("[extra]\nLine = \"2px\"", 'extra.Line: use a-z, 0-9 and "-", 30 characters at most'),
        ("[files]\nscript = \"a.js\"", "files.script: unknown name"),
        ("[files]\nfonts = \"a.woff2\"", "files.fonts: must be a list"),
        ("[files]\ncss = [\"theme.css\"]", "files.css: must be one name"),
        ("[files]\nfonts = [\"a.woff2\"]", "files.licenses: is required with files.fonts"),
        ("[files]\npreload = [\"a.woff2\"]", "files.preload: 'a.woff2' is not in files.fonts"),
        ("[migration]\nstack = \"old\"", "migration.stack: must be one of core, legacy"),
        ("[migration]\nknown_contrast = [\"light: link on bg\"]", "migration.known_contrast: is only for legacy themes"),
    ],
)
def test_errors_in_the_optional_tables(make_theme, add, expected):
    assert expected in errors(make_theme(add=f"\n{add}\n"))


@pytest.mark.parametrize(
    "path",
    ["../a.css", "/etc/a.css", "a/../b.css", "https://example.com/a.css", "a.css?x", "a b.css", ".a.css", "a/b/c/d.css", "a.svg"],
)
def test_a_file_stays_in_the_folder(make_theme, path):
    (error,) = errors(make_theme(add=f'\n[files]\ncss = "{path}"\n'))

    assert error.startswith("files.css:")


@pytest.mark.parametrize(
    "path",
    ["css/themes/other/main.css", "css/base.css", "css/themes/sample/../other/main.css", "//example.com/a.css"],
)
def test_the_old_stylesheet_is_the_one_of_the_theme(make_theme, path):
    add = f'\n[migration]\nstack = "legacy"\nlegacy_css = "{path}"\n'

    assert errors(make_theme(add=add)) == [
        "migration.legacy_css: must be a file in css/themes/sample/"
    ]


def quoted(value):
    """The value as TOML text, so that the check sees it as it is."""
    return '"' + "".join(f"\\U{ord(letter):08X}" for letter in value) + '"'


@pytest.mark.parametrize("value", HOSTILE)
@pytest.mark.parametrize("name", ["bg", "border", "footer-bg", "motion", "font-body", "shadow-1"])
def test_hostile_values_never_pass(make_theme, name, value):
    line = f"{name} = {quoted(value)}\n"
    if name in tokens.SHARED:
        old = 'font-body    = "system-ui, sans-serif"\n'
        extra = "" if name == "font-body" else old
        changes = {old: extra + line}
    else:
        old = {"bg": 'bg            = "#F7F7F5"\n', "border": 'border        = "#C9C9C2"\n'}
        old = old.get(name, 'focus         = "#1D4E89"\n')
        changes = {old: line if name != "footer-bg" else old + line}

    assert any(f".{name}:" in error for error in errors(make_theme(changes=changes)))


@pytest.mark.parametrize("value", HOSTILE)
def test_hostile_values_never_pass_outside_the_tokens(make_theme, value):
    add = (
        f"\n[extra]\nline = {quoted(value)}\n"
        f"[tones.light]\ngold = {{ bg = {quoted(value)}, text = \"#000000\" }}\n"
    )

    found = errors(make_theme(add=add))

    assert any(error.startswith("extra.line:") for error in found)
    assert any(error.startswith("tones.light.gold.bg:") for error in found)


def test_control_characters_do_not_reach_the_log(make_theme):
    (error,) = errors(make_theme(add='\n[extra]\n"a\\u001b[2J\\nb" = "2px"\n'))

    assert error.isprintable()


def test_the_slug_is_the_name_of_the_folder(make_theme):
    folder = make_theme(changes={'"sample"': '"other"'})

    assert errors(folder) == ['slug: must be the name of the folder, "sample"']


@pytest.mark.parametrize("slug", ["a", "9lives", "Upper", "a_b", "x" * 21])
def test_wrong_slugs(make_theme, slug):
    assert errors(make_theme(slug)) == ['slug: use a-z, 0-9 and "-", 2 to 20 characters']


def test_all_the_errors_come_together(make_theme):
    found = errors(make_theme(changes={'"1.0.0"': '"1"', '"#C46A1B"': '"red"'}))

    assert len(found) == 2


# -- The file -------------------------------------------------------------------


def test_a_folder_without_manifest(tmp_path):
    assert errors(tmp_path) == ["the file is missing"]


def test_a_manifest_that_is_too_large(make_theme):
    folder = make_theme(add="# " + "x" * manifest.MAX_BYTES)

    assert errors(folder) == ["larger than 32 KB"]


def test_symbolic_links_are_refused(make_theme, tmp_path):
    folder = make_theme()
    (tmp_path / "linked").symlink_to(folder)
    (folder / "theme.toml").rename(tmp_path / "elsewhere.toml")
    (folder / "theme.toml").symlink_to(tmp_path / "elsewhere.toml")

    assert errors(folder) == ["symbolic links are not allowed"]
    assert errors(tmp_path / "linked") == ["symbolic links are not allowed"]


@pytest.mark.parametrize(
    "content",
    [
        b"contract = ",
        b"\xff\xfe\x00",
        b"a = " + b"[" * 20_000,
        b"a = " + b"9" * 5_000,
        b"",
        b"[tokens]\nlight = 5\n[label]\nen = []",
        b'tokens = "x"\nlabel = 1\nfiles = []\nmodes = ["light"]\nslug = 3',
        b'modes = ["light"]\n[files]\nfonts = 5\npreload = ["a.woff2"]',
    ],
)
def test_no_content_raises_anything_else(make_theme, content):
    folder = make_theme()
    (folder / "theme.toml").write_bytes(content)

    assert errors(folder)
