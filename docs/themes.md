# Themes

A theme is a folder in [`clubcms/themes/`](../clubcms/themes/) with a manifest,
`theme.toml`, that describes its look: colours, fonts, sizes and the shape of some parts
of the page.

Six themes come with the project: `velocity`, `heritage`, `terra`, `zen`, `clubs` and
`tricolore`. Choose one in the admin, under Settings > Site Settings > Theme.

## What works today

The pages still load the old stylesheet of each theme,
`static/css/themes/<slug>/main.css`. The manifest names that stylesheet and gives the
colours of the browser bar and of the installed app.

The other values wait for the common stylesheet, which is in the
[planned work](BACKLOG.md). You can write and check a new theme now, but a site cannot
use it until then: it would get the fallback theme.

## Write a theme

1. Copy the [starter manifest](../clubcms/apps/core/theming/starter/theme.toml) to
   `clubcms/themes/<slug>/theme.toml`. The slug is the name of the folder.
2. Change the slug, the label and the values. The
   [manifest reference](../clubcms/themes/README.md) lists every name.
3. Add a `README.md` with the author, the licence and the idea behind the look.
4. From the `clubcms/` folder, run `python manage.py check_theme <slug>`.
5. Restart the site. Each process reads the themes once, when it needs them first.

Keep the values that repeat in one place. `link = "{brand}"` follows the brand colour when
somebody changes it.

## Check a theme

```bash
python manage.py check_theme                  # every installed theme
python manage.py check_theme zen              # one theme, with its contrast table
python manage.py check_theme path/to/folder   # a theme that is not installed
```

The command only reads. It names the file and the key of each error, and ends with an
error if a theme does not pass. It checks:

- the names and the format of all values in the manifest
- the contrast of each text on its background
- the same contrast with some sample colours of a club
- the files: all listed, all present, of the right type
- the rules for `theme.css`

### Contrast

The minimum comes from WCAG 2.2, level AA: 4.5:1 for text and 3:1 for the focus outline.
Below it the theme does not pass. Body text under 7:1 only gives a note.

In the themes that use an old stylesheet, `migration.known_contrast` lists the pairs below
the minimum when this check was added. A new pair below the minimum is an error. A listed
pair that has reached the minimum must leave the list.

## Colours of the club

A colour scheme chosen in the site settings replaces the background, text, brand, action
and accent colours of the theme. `[scheme]` says which colour of the club each role takes:

```toml
[scheme]
brand  = "primary"
action = "secondary"
accent = "accent"
```

The site then chooses the text on brand and action again, and makes the other texts
lighter or darker if they need it to stay readable. The body text of the club stays as it
is. Today this applies to the browser bar and the installed app. The pages will follow
with the common stylesheet.

## The stylesheet of a theme

Try the tokens, the variants and the tones first. For decoration that they cannot express, a
theme can have one `theme.css`, listed in `[files]`:

- 15 KB at most, all inside `@layer theme { }`. Only `@font-face` stays outside.
- Colours come from the tokens: `var(--color-accent)`, never `#C46A1B`.
- Its own variables and animations start with the slug: `--zen-dots`, `zen-shake`.
- Size, position and spacing only on `::before` and `::after`.
- `@media` only for `prefers-reduced-motion` and `hover`.
- No `!important`, no `@import`, no address outside `@font-face`.

These rules keep the themes tidy. They do not make the stylesheet of a stranger safe:
install only themes that you trust.

## When a theme cannot be used

If the folder is missing or the manifest has an error, the theme is left out and the rest
of the site keeps working:

- The pages use the theme in the `FALLBACK_THEME` setting, `velocity`.
- The admin home shows a notice to the people who can change the site settings.
- The log has an error with the name of the theme.
- `python manage.py check` gives the warning `core.W003` with the errors of the manifest.

The choice in the site settings does not change. The theme comes back when its folder is
in order and the site restarts.

## Use the colours in Python

Some places cannot read the CSS variables of a page, such as an image or an email. They
take the colours from [`theming/resolver.py`](../clubcms/apps/core/theming/resolver.py):

```python
from apps.core.theming.resolver import for_settings

background = for_settings(site_settings).colours["nav-bg"]
```

The keys are the names in the [manifest reference](../clubcms/themes/README.md). Do not
write the colours of a theme in Python code.
