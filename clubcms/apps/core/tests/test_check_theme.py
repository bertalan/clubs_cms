"""manage.py check_theme and the rules behind it."""

from io import StringIO

import pytest
from django.core.management import CommandError, call_command
from PIL import Image

from apps.core.theming import contract, registry, stylesheet
from apps.core.theming.manifest import load

CSS = """
/* Decoration */
@font-face { font-family: 'A'; src: url("fonts/a.woff2") format("woff2"); }
@layer theme {
  .card { border-inline-start: 4px solid var(--color-accent); --sample-line: 2px; }
  .card::before, .card::after { content: ""; position: absolute; inset: 0; width: 4px; }
  .btn { background: color-mix(in srgb, var(--color-brand) 20%, transparent); }
  @media (prefers-reduced-motion: reduce) { .card { transform: none; } }
  @media (hover) { .card:hover { transform: rotate(-1deg); } }
  @keyframes sample-wave { from { opacity: 0; } to { opacity: 1; } }
}
"""


def run(*args):
    out = StringIO()
    try:
        call_command("check_theme", *args, stdout=out)
    except CommandError as error:
        return out.getvalue(), str(error)
    return out.getvalue(), None


def check(folder):
    return contract.check(load(folder))


# -- Command --------------------------------------------------------------------


def test_the_bundled_themes_have_no_new_problem():
    output, error = run()

    assert error is None, output
    for slug in registry.installed().themes:
        assert f"{slug}: " in output


def test_a_good_theme(make_theme):
    make_theme("good")

    output, error = run("good")

    assert error is None
    assert "good: OK" in output
    assert "of 4.5  light: text on bg" in output


def test_a_theme_outside_the_installed_ones(make_theme, tmp_path):
    folder = make_theme("draft", parent=tmp_path / "drafts")

    assert run(str(folder))[1] is None
    assert run(str(folder / "theme.toml"))[1] is None


def test_a_broken_theme_ends_with_an_error(make_theme):
    make_theme("good")
    folder = make_theme("bad", changes={'"#C46A1B"': '"red"'})

    for output, error in (run(), run("bad")):
        assert error == "Not valid: bad."
        assert f"{folder / 'theme.toml'}: tokens.light.accent: invalid value 'red'" in output


def test_an_unknown_name_ends_with_an_error():
    assert "neither an installed theme nor a folder" in run("nothing")[1]


def test_no_theme_at_all_is_an_error(settings, tmp_path):
    settings.THEME_DIRS = [tmp_path]

    assert run()[1] == "No theme is installed."


def test_the_command_changes_no_file(make_theme):
    folder = make_theme("good")
    before = {path: path.stat().st_mtime_ns for path in folder.rglob("*")}

    run("good")

    assert {path: path.stat().st_mtime_ns for path in folder.rglob("*")} == before


# -- Contrast -------------------------------------------------------------------


def test_text_below_the_minimum_is_an_error(make_theme):
    # 4.48 on white: it must not pass after rounding.
    report = check(make_theme(changes={'"#555555"': '"#777777"'}))

    assert "contrast, light: text-muted on surface: 4.47, needs 4.5" in report.errors


def test_focus_needs_less_than_text(make_theme):
    focus = 'focus         = "#1D4E89"'
    good = check(make_theme("good", changes={focus: 'focus = "#808080"'}))
    bad = check(make_theme("bad", changes={focus: 'focus = "#999999"'}))

    assert not good.errors
    assert any("focus on surface-muted" in error for error in bad.errors)


def test_the_target_of_the_main_text_is_a_note(make_theme):
    changes = {'text          = "#1A1A1A"': 'text = "#595959"'}
    report = check(make_theme(changes=changes))

    assert not report.errors
    assert any("light: text on bg: 6" in note for note in report.notes)
    assert not any("surface-muted" in note for note in report.notes)


def test_navigation_states_and_tones_are_checked(make_theme):
    report = check(
        make_theme(
            changes={'focus         = "#1D4E89"': 'focus = "#1D4E89"\n'
                     'nav-fg = "#33506F"\nerror-bg = "#FEF2F2"\nerror-fg = "#FCA5A5"'},
            add='\n[tones.light]\ngold = { bg = "#D4A520", text = "#FFFFFF" }\n',
        )
    )

    text = "\n".join(report.errors)
    assert "nav-fg on nav-bg" in text
    assert "error-fg on error-bg" in text
    assert "text on tone gold" in text


def test_a_tone_that_only_a_club_makes_unreadable(make_theme):
    add = '\n[tones.light]\nstrong = { bg = "{brand}", text = "#FFFFFF" }\n'
    report = check(make_theme(add=add))

    (error,) = report.errors
    assert "sample colours 'pale brand', light: text on tone strong" in error


def test_only_the_listed_failures_are_known(make_theme):
    changes = {'"#555555"': '"#777777"'}
    listed = 'known_contrast = ["light: text-muted on bg", "light: text on bg"]\n'
    folder = make_theme(changes=changes, css="")
    path = folder / "theme.toml"
    path.write_text(path.read_text() + listed)

    report = check(folder)

    assert [str(pair) for pair in report.known] == ["light: text-muted on bg"]
    assert any("text-muted on surface:" in error for error in report.errors)
    assert (
        "migration.known_contrast: remove 'light: text on bg', it does not fail"
        in report.errors
    )


# -- Files ----------------------------------------------------------------------

FILES = """
[files]
preview  = "preview.webp"
css      = "theme.css"
fonts    = ["fonts/a.woff2"]
licenses = ["fonts/OFL.txt"]
"""


@pytest.fixture()
def full_theme(make_theme):
    folder = make_theme(add=FILES)
    (folder / "fonts").mkdir()
    (folder / "fonts/a.woff2").write_bytes(b"wOF2....")
    (folder / "fonts/OFL.txt").write_text("Licence")
    (folder / "theme.css").write_text(CSS)
    Image.new("RGB", (1200, 750)).save(folder / "preview.webp")
    return folder


def test_a_theme_with_all_its_files(full_theme):
    report = check(full_theme)

    assert not report.errors
    assert not report.notes


def test_files_that_do_not_match_the_manifest(full_theme):
    (full_theme / "script.js").write_text("alert(1)")
    (full_theme / "fonts/OFL.txt").unlink()
    (full_theme / "README.md").unlink()
    (full_theme / "link.txt").symlink_to("/etc/hosts")

    text = "\n".join(check(full_theme).errors)

    assert "script.js: is not in [files]" in text
    assert "files: fonts/OFL.txt does not exist" in text
    assert "README.md: is missing" in text
    assert "link.txt: symbolic links are not allowed" in text


def test_the_content_of_the_files(full_theme):
    Image.new("RGB", (100, 100)).save(full_theme / "preview.webp")
    (full_theme / "fonts/a.woff2").write_text("<svg>")
    (full_theme / "theme.css").write_text(".card { color: red }")

    assert check(full_theme).errors == [
        "preview.webp: must be a WebP image of 1200x750",
        "theme.css: .card: only @font-face can be outside @layer theme",
        "fonts/a.woff2: is not a WOFF2 font",
    ]


def test_a_missing_preview_is_a_note(make_theme):
    report = check(make_theme())

    assert not report.errors
    assert report.notes == ["files.preview: is missing, 1200x750 in WebP"]


# -- theme.css ------------------------------------------------------------------


def css_errors(text):
    return stylesheet.errors(text.encode(), "sample", ["fonts/a.woff2"])


def test_a_good_stylesheet():
    assert css_errors(CSS) == []


@pytest.mark.parametrize(
    ("rule", "expected"),
    [
        (".a { color: #fff; }", "use a token, not a colour"),
        (".a { color: rgb(0 0 0); }", "rgb() is not allowed"),
        (".a { border: 1px solid Red; }", "use a token, not a colour"),
        (".a { display: none; }", "layout is only for"),
        (".a { margin-top: 1px; }", "layout is only for"),
        (".a { MAX-WIDTH: 1px; }", "layout is only for"),
        (".a::before, .b { position: fixed; }", "layout is only for"),
        (".a { opacity: 1 !important; }", "!important is not allowed"),
        (".a { --color-text: var(--color-bg); }", "own variables must start with --sample-"),
        (".a { background: url(x.png); }", "url() is not allowed"),
        (".a { background: image-set(var(--a)); }", "image-set() is not allowed"),
        (".a { width: expression(alert(1)); }", "expression() is not allowed"),
        (".a { .b { opacity: 1; } }", "is not a declaration"),
        ("@import 'x.css';", "is outside a rule"),
        ("@media (min-width: 1px) { .a { opacity: 1; } }", "is not allowed"),
        ("@supports (color: red) { .a { opacity: 1; } }", "is not allowed"),
        ("@keyframes wave { from { opacity: 0; } }", "the name must start with sample-"),
    ],
)
def test_rules_that_are_refused(rule, expected):
    found = css_errors(f"@layer theme {{ {rule} }}")

    assert any(expected in error for error in found), found


@pytest.mark.parametrize(
    "text",
    [
        "@import url(https://example.com/x.css);",
        ".a { opacity: 1; }",
        "@layer utilities { .a { opacity: 1; } }",
        "@font-face { src: url(https://example.com/a.woff2); }",
        "@font-face { src: url('../a.woff2'); }",
        "@layer theme { .a { c\\6f lor: red; } }",
        "@layer theme { .a { opacity: 1; }",
        "@layer theme { } }",
        "@layer theme { .a::before { content: 'x; } }",
        "@layer theme { /* .a { opacity: 1; } }",
        "@layer theme { " + ".a { opacity: 1; }" * 1000 + " }",
    ],
)
def test_stylesheets_that_are_refused(text):
    assert css_errors(text)
