# Libraries and fonts of others

The files in this repository that come from other projects. The site serves them itself, so
opening a page does not contact the places they come from. The licence of each one is in
its folder.

## Libraries

| Library | Version | Folder | Source | Licence |
|---|---|---|---|---|
| Font Awesome Free | 6.7.2 | `static/vendor/fontawesome/` | npm, `@fortawesome/fontawesome-free` | Fonts: SIL OFL 1.1. CSS: MIT. The brand icons are trademarks of their owners |
| Leaflet | 1.9.4 | `static/vendor/leaflet/` | npm, `leaflet` | BSD 2-Clause |

Both packages matched the SHA-512 checksum that npm publishes for them. Two files differ
from the published ones:

- `all.min.css` does not name the `.ttf` copy of each font. Every browser that the site
  supports reads the `.woff2` one, and the `.ttf` files are not here.
- `leaflet.js` ends without the line that names its source map, which is not here either.

On a live site `collectstatic` stops when a stylesheet or a script names a missing file.
`apps/core/tests/test_vendor.py` puts back what we removed and compares the result with the
published checksum, so do not edit these files by hand.

## Fonts

| Font | Google Fonts version | Weights | Folder | Copyright |
|---|---|---|---|---|
| Inter | 21 | 400, 600, 700, 900 | `themes/velocity/fonts/` | The Inter Project Authors |
| Rajdhani | 17 | 400, 600, 700 | `themes/velocity/fonts/` | Indian Type Foundry |
| Lato | 25 | 400, 700 | `themes/heritage/fonts/` | tyPoland Lukasz Dziedzic |
| Playfair Display | 40 | 400, 600, 700, 900 | `themes/heritage/fonts/` | The Playfair Display Project Authors |
| Montserrat | 31 | 400, 600, 800, 900 | `themes/tricolore/fonts/` | The Montserrat.Git Project Authors |

They all have the SIL Open Font License 1.1. The `.woff2` files are the ones that Google
Fonts serves, unchanged, for the Latin and Latin Extended characters. The browser downloads
the second group only for a page that needs it, for example for a name such as Łukasz.
Google publishes no checksum for them. The licences come from the
[google/fonts](https://github.com/google/fonts) repository.

Inter, Playfair Display and Montserrat have all their weights in one file. "Lato" and
"Playfair Display" are reserved names: a font that you changed, even only to make it
smaller, needs another name.

## Update one

1. Download the new version from the source in the table and check its checksum.
2. Replace the files and the licence, and repeat the two changes above.
3. Update the version here and the checksum in `test_vendor.py`.
4. Run `apps/core/tests/test_vendor.py` and `apps/core/tests/test_theme_fonts.py`.

For a font, also check the `unicode-range` lines in the stylesheet of the theme, the
`[files]` section of its `theme.toml`, and run `python manage.py check_theme`.
