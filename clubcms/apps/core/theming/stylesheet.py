"""
The rules for ``theme.css``: decoration only, inside ``@layer theme``.

It reads the small part of CSS that a theme needs and refuses the rest. This is a
check for authors, on files that the server's owner installs. It does not make a
stylesheet from a stranger safe to publish.
"""

import re

from PIL import ImageColor

MAX_BYTES = 15 * 1024

# Comments, quoted text, the signs that give the structure, anything else.
# Escapes are left out: with a backslash a name can hide from the checks.
PIECE = re.compile(
    r"""/\*.*?\*/|"[^"\\\n]*"|'[^'\\\n]*'|[{};]|[^{};"'\\/]+|/(?!\*)""", re.DOTALL
)
QUOTED = re.compile(r"""^["'](.*)["']$""")
MEDIA = re.compile(r"@media \((?:prefers-reduced-motion|hover)(?:: ?[a-z-]+)?\)")
PSEUDO_ELEMENT = re.compile(r"::(?:before|after)$")
LAYOUT = re.compile(
    r"display|position|float|clear|order|gap|(?:row|column)-gap|columns?(?:-.+)?"
    r"|(?:grid|flex|margin|padding|inset)(?:-.+)?|top|right|bottom|left"
    r"|(?:min-|max-)?(?:width|height|inline-size|block-size)"
)
FUNCTIONS = frozenset(
    (
        "var calc min max clamp color-mix"
        " linear-gradient radial-gradient conic-gradient"
        " repeating-linear-gradient repeating-radial-gradient"
        " translate translatex translatey scale scalex scaley rotate skew skewx skewy"
        " blur brightness contrast saturate drop-shadow"
        " cubic-bezier steps polygon circle ellipse inset"
    ).split()
)
FONT_FUNCTIONS = frozenset(("url", "format"))


def errors(content: bytes, slug: str, fonts: list[str]) -> list[str]:
    if len(content) > MAX_BYTES:
        return [f"larger than {MAX_BYTES // 1024} KB"]
    try:
        nodes = _parse(content.decode())
    except ValueError as error:
        return [f"cannot be read: {error}"]
    found = []
    for prelude, block in nodes:
        if prelude == "@font-face" and block is not None:
            for declaration, nested in block:
                if nested is not None:
                    found.append("@font-face: blocks inside are not allowed")
                found += _font_errors(declaration, fonts)
        elif prelude == "@layer theme" and block is not None:
            found += _rule_errors(block, slug)
        else:
            found.append(f"{prelude[:60]}: only @font-face can be outside @layer theme")
    return list(dict.fromkeys(found))


def _parse(text):
    """A list of (text, block). The block is None for a declaration."""
    root = []
    open_blocks = [root]
    current = ""
    position = 0
    while position < len(text):
        piece = PIECE.match(text, position)
        if not piece:
            line = text.count("\n", 0, position) + 1
            raise ValueError(f"{text[position]!r} on line {line}")
        position = piece.end()
        piece = piece[0]
        if piece.startswith("/*"):
            current += " "
        elif piece == "{":
            block = []
            open_blocks[-1].append((" ".join(current.split()), block))
            open_blocks.append(block)
            current = ""
        elif piece in ";}":
            if current.strip():
                open_blocks[-1].append((" ".join(current.split()), None))
            current = ""
            if piece == "}":
                open_blocks.pop()
                if not open_blocks:
                    raise ValueError("a block is closed twice")
        else:
            current += piece
    if len(open_blocks) > 1 or current.strip():
        raise ValueError("a block is not closed")
    return root


def _rule_errors(nodes, slug):
    for prelude, block in nodes:
        if block is None:
            yield f"{prelude[:60]}: is outside a rule"
        elif MEDIA.fullmatch(prelude):
            yield from _rule_errors(block, slug)
        elif prelude.startswith("@keyframes "):
            if not prelude.startswith(f"@keyframes {slug}-"):
                yield f"{prelude[:60]}: the name must start with {slug}-"
            for _, frame in block:
                yield from _declaration_errors(prelude, frame or [], slug)
        elif prelude.startswith("@"):
            yield f"{prelude[:60]}: is not allowed"
        else:
            yield from _declaration_errors(prelude, block, slug)


def _declaration_errors(selector, block, slug):
    decoration = all(
        PSEUDO_ELEMENT.search(part.strip()) for part in selector.split(",")
    )
    for text, nested in block:
        name, colon, value = text.partition(":")
        name, value = name.strip().lower(), value.strip().lower()
        where = f"{selector[:60]}, {name[:40]}"
        if nested is not None or not colon:
            yield f"{where}: is not a declaration"
            continue
        if name.startswith("--") and not name.startswith(f"--{slug}-"):
            yield f"{where}: own variables must start with --{slug}-"
        if LAYOUT.fullmatch(name) and not decoration:
            yield f"{where}: layout is only for ::before and ::after"
        if "!" in value:
            yield f"{where}: !important is not allowed"
        yield from (f"{where}: {error}" for error in _value_errors(value))


def _value_errors(value):
    # Neither quoted text nor the names of variables are colours.
    value = re.sub(r"""["'][^"']*["']|--[\w-]+""", " ", value)
    for name in re.findall(r"([\w-]*)\(", value):
        if name and name not in FUNCTIONS:
            yield f"{name}() is not allowed"
    if re.search(r"#[0-9a-f]{3}", value) or any(
        word in ImageColor.colormap for word in re.findall(r"[a-z-]+", value)
    ):
        yield "use a token, not a colour"


def _font_errors(declaration, fonts):
    for name, argument in re.findall(r"([\w-]+)\(([^)]*)\)", declaration):
        address = QUOTED.sub(r"\1", argument.strip())
        if name.lower() not in FONT_FUNCTIONS:
            yield f"@font-face: {name}() is not allowed"
        elif name.lower() == "url" and address not in fonts:
            yield f"@font-face: {address[:60]} is not in files.fonts"
