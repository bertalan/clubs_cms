# Theme manifest

The names that `theme.toml` accepts, contract 1. Any other name is an error. To write and
check a theme, read [docs/themes.md](../../docs/themes.md). The smallest complete manifest
is the [starter](../apps/core/theming/starter/theme.toml).

## Sections

| Name | Value |
|---|---|
| `contract` | `1` |
| `slug` | The name of the folder: `a-z`, `0-9` and `-`, from 2 to 20 characters |
| `version` | Three numbers: `1.0.0` |
| `author` | Required |
| `license` | Required |
| `modes` | `["light"]`, `["dark"]` or both. The first is the default |
| `label` | The name people read. `en` is required and stands in for `it`, `de`, `fr` and `es` if they are missing |
| `description` | One sentence, in the same languages |
| `files` | Every file of the folder except `theme.toml` and `README.md` |
| `tokens` | Fonts, sizes and shadows, then the colours in `[tokens.light]` and `[tokens.dark]` |
| `scheme` | Which colour of the club replaces `brand`, `action` and `accent` |
| `variants` | The shape of some parts of the page |
| `tones` | Extra pairs of background and text, in `[tones.light]` and `[tones.dark]` |
| `slots` | The tone of some sections |
| `extra` | Values that only the `theme.css` of the theme reads |
| `migration` | Only for the themes that still use their old stylesheet |

## Required colours

Write a colour as `#RRGGBB`. A value can point to another token of the same mode: `"{brand}"`.

| Name | Use |
|---|---|
| `bg` | Page background |
| `surface` | Cards and panels |
| `surface-muted` | Areas that stand apart from the page |
| `text` | Body text |
| `text-muted` | Dates, captions, notes |
| `heading` | Headings |
| `border` | Borders of cards, fields and tables. It can be transparent: `#RRGGBBAA` |
| `brand` | The main colour of the theme |
| `on-brand` | Text on `brand` |
| `action` | Main buttons |
| `on-action` | Text on `action` |
| `action-hover` | Main buttons under the pointer |
| `link` | Links in the text |
| `link-hover` | Links under the pointer |
| `accent` | Decoration without text |
| `accent-text` | Small text in the accent colour |
| `focus` | The outline of the element that has the keyboard focus |

## Colours with a default

| Name | Default |
|---|---|
| `on-action-hover` | `{on-action}` |
| `action-edge` | `{action}` |
| `nav-bg` | `{brand}` |
| `nav-fg` | `{on-brand}` |
| `nav-fg-active` | `{on-brand}` |
| `nav-border` | `{brand}` |
| `footer-bg` | `{brand}` |
| `footer-fg` | `{on-brand}` |
| `footer-muted` | `{on-brand}` |
| `footer-link` | `{on-brand}` |

`nav-border` can be transparent.

## Optional colours

| Name | Use |
|---|---|
| `success-bg`, `success-fg`, `success-border` | Messages after an action that worked |
| `warning-bg`, `warning-fg`, `warning-border` | Warnings |
| `error-bg`, `error-fg`, `error-border` | Errors |
| `info-bg`, `info-fg`, `info-border` | Other messages |
| `hero-overlay` | The layer between the hero image and its text. It can be transparent |

## Fonts, sizes and shadows

These have one value for both modes. Only the two fonts are required.

| Name | Example |
|---|---|
| `font-body` | `'Segoe UI', system-ui, sans-serif` |
| `font-heading` | `Georgia, serif` |
| `heading-weight` | `700` |
| `heading-case` | `uppercase` |
| `heading-tracking` | `-0.02em` |
| `label-case` | `none` |
| `radius-s` | `4px` |
| `radius-m` | `8px` |
| `radius-control` | `6px` |
| `radius-round` | `999px` |
| `border-width` | `1px` |
| `shadow-1` | `0 1px 3px #00000033` |
| `shadow-2` | `0 8px 24px #00000033` |
| `shadow-focus` | `0 0 0 3px #1D4E8966` |
| `motion` | `200ms` |
| `hover-lift` | `-3px` |
| `section-pad` | `3.5rem` |
| `content-max` | `1200px` |
| `hero-height` | `70vh` |
| `hero-image-opacity` | `0.6` |

## Variants

The first value is the default.

| Name | Values |
|---|---|
| `nav` | `sticky`, `fixed`, `static` |
| `hero` | `band`, `band-start`, `full`, `boxed` |
| `page-header` | `band`, `image`, `boxed` |
| `section-head` | `center`, `line`, `eyebrow` |
| `section-edge` | `flat`, `slant` |
| `stats` | `band`, `cards` |
| `events` | `cards`, `side`, `rows`, `rows-large`, `agenda` |
| `gallery` | `grid`, `mosaic`, `masonry` |

## Slots

A slot takes the name of a tone: `page`, `surface`, `brand`, or one from `[tones]`.
`stats` and `cards` also take a list.

| Name | Section |
|---|---|
| `stats` | The numbers of the club |
| `cards` | Rows of cards |
| `newsletter` | The newsletter form |
| `cta` | The call to action |
| `header` | The header of every page without its own slot |
| `header-about` | The header of the about page |
| `header-events` | The header of the events |
| `header-gallery` | The header of the gallery |
| `header-contact` | The header of the contact page |

## Files

| Name | Value |
|---|---|
| `preview` | One `.webp` image of 1200x750 pixels |
| `css` | One `.css` file. Its rules are in [docs/themes.md](../../docs/themes.md#the-stylesheet-of-a-theme) |
| `fonts` | A list of `.woff2` files |
| `preload` | The fonts of the list above that the first screen needs |
| `licenses` | A list of `.txt` files. Required with `fonts` |
