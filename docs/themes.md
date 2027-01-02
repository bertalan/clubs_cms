# Themes

A theme is a folder in [`clubcms/themes/`](../clubcms/themes/) with a manifest,
`theme.toml`, that describes its look: colours, fonts, sizes and the shape of some parts
of the page.

Six themes come with the project: `velocity`, `heritage`, `terra`, `zen`, `clubs` and
`tricolore`. Choose one in the admin, under Settings > Themes.

## What works today

The pages still load the old stylesheet of each theme,
`static/css/themes/<slug>/main.css`. The manifest names that stylesheet and gives the
colours of the browser bar and of the installed app.

A full button must be easy to tell from the page around it, at least 3:1. Where its fill is
not, the stylesheet of the theme gives its border another colour with
`--color-button-edge`, and `--color-button-edge-hover` for the button under the pointer.
The border is always there, so the button keeps its size. The six themes do it in dark mode,
and all but `clubs` in light mode too. In `clubs` the red button on a card has 2.98:1. The
same goes for the button of an event, the chosen filter of a list, the button in the menu and
the one that calls 112.

With the colours of a club the site computes the border: `--club-primary-edge`,
`--club-secondary-edge` and `--club-accent-edge` are the colour of the club, darker or
lighter only if it needs to be. The filters read it from `--color-secondary-edge`. In the
manifest the same value is `action-edge`. It is the
colour of the button unless the theme says otherwise.

The other values wait for the common stylesheet, which is in the
[planned work](BACKLOG.md). You can write and check a new theme now, but a site cannot
use it until then: it would get the fallback theme.

## The page of the themes

Settings > Themes shows a card for each theme: a small picture in its colours, the author,
light or dark, the texts that are hard to read, and its state. From there you can:

- choose the theme of each site, among those that are on
- turn a theme on or off. The theme of a site cannot go off: choose another one first
- try a theme, also one that is off. Only you see it, in that browser, until you press
  "Stop the trial" in the bar at the bottom of the pages or log out. To compare two themes
  on the same page, press "Go to the themes" in that bar and try the other one: the page
  opens again. The trial works on the site with the same address as the admin

The page needs the permission "Can manage the themes". Superusers have it, and a group can
get it under Settings > Groups. People who can change the site settings can still choose
the theme there, among those that are on.

On and off are about what can be chosen. They never change the look of a site that already
has the theme. On a [demo site](operations.md#demo-site) the menu for visitors offers the
themes that are on.

## From the folders to the database

The folders hold the files. The `Theme` table says which themes exist and which are on,
and it has a copy of each manifest. The pages read only the table, so a change reaches
every process at the next request, without a restart.

`migrate` copies the manifests from the folders to the table. To do it by hand, after a
change to a folder:

```bash
python manage.py sync_themes            # only shows what would change
python manage.py sync_themes --apply
```

- On a new site every theme is on. A theme added later arrives off.
- A row is never deleted. When a missing folder comes back, its theme is as it was.
- If no theme is found at all, the table stays as it is.
- The command ends with an error if a site uses a theme that cannot be used, and names the
  site.

## Write a theme

1. Copy the [starter manifest](../clubcms/apps/core/theming/starter/theme.toml) to
   `clubcms/themes/<slug>/theme.toml`. The slug is the name of the folder.
2. Change the slug, the label and the values. The
   [manifest reference](../clubcms/themes/README.md) lists every name.
3. Add a `README.md` with the author, the licence and the idea behind the look.
4. From the `clubcms/` folder, run `python manage.py check_theme <slug>`.
5. Run `python manage.py sync_themes --apply`, then turn the theme on in the admin.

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

The minimum comes from WCAG 2.2, level AA: 4.5:1 for text, and 3:1 for the focus outline and
for the edge of a main button on the page and on a card. Below the minimum the theme does
not pass. Body text under 7:1 only gives a note.

If `action` is too close to the page or to a card, give `action-edge` a darker or lighter
version of the same colour.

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
with the common stylesheet: until then they use the colours of the club as they are.

If those colours leave a text under 4.5:1, or the focus outline under 3:1, the admin names
it and saves all the same. The warning appears after saving the site settings or a colour
scheme, and it stays on the page of the themes. The calculation is in
[`readability.py`](../clubcms/apps/core/theming/readability.py) and follows the manifest,
so a colour that only the old stylesheet has is not checked.

## Light, dark and automatic

In the site settings a club chooses the light version, the dark one or "Automatic". With
"Automatic" the phone or the computer of each visitor decides, without a script.

A colour scheme is made for one version: its "Dark mode" says which one. With a scheme,
"Light" and "Dark" follow it, and the settings say so after saving if they differ. With
"Automatic" each scheme colours its own version, and a version without a scheme keeps the
colours of the theme.

In the old stylesheets a dark rule starts with `.dark-mode`, and a rule for the light version
only with `html:not(.dark-mode)`. Write each rule once, and never write
`prefers-color-scheme`: a club that chooses the light version would get a dark piece. From
`css/base.css` the site makes `css/base.auto.css`, where the same rules ask the device, and
does the same for the stylesheet of each theme. The code is in
[`automatic.py`](../clubcms/apps/core/theming/automatic.py). `collectstatic` writes these
files with the others.

That code cannot rewrite every shape of a dark rule. Write `.dark-mode .card { }`, one
selector for each rule or a list with commas, and keep `.dark-mode`:

- out of a block with other rules inside: not `.dark-mode { .card { } }`
- out of parentheses: not `:is(.dark-mode .card, .box)` but `.dark-mode .card, .box`. Only
  `html:not(.dark-mode)`, at the start of the selector, is right
- out of `@scope` and `@supports`, and never as an attribute: not `[class~="dark-mode"]`

With another shape `python manage.py check` and `collectstatic` give the warning
`core.W005` with the selector, and go on. A site with that theme works, but "Automatic" is
then the light version for everybody. Correct the rule, run `collectstatic` and restart.

The membership card, the emails and the installed app are the same for every visitor. With
"Automatic" they use the colours of the light version.

## Links in the texts

A link that staff write in a text has the class `text-link`, which
[`richtext.html`](../clubcms/templates/wagtailcore/shared/richtext.html) gives to every rich
text. `base.css` underlines it: some people do not see that its colour is different. A theme
can change the colour and never takes the line away, also under the pointer. Menus, cards,
buttons and lists of links do not have the class. `test_links_in_texts.py` checks the six
themes on a page of every type.

Show a rich text with the filter `richtext`, never with `safe`. Without it a link to a page of
the site has no address.

## The menu

Up to 1023px the menu opens with a button. From 1024px it is a row. `base.css` has the
layout of both, and a theme gives the colours:

- `.site-nav__links` has the colour of the text on the bar. In the menu behind the button,
  submenus and languages have no ground of their own, so they use this colour too.
- On a wide screen a submenu is a panel. Its ground and its text are in
  `.site-nav__dropdown-menu` and `.site-nav__lang-menu`.
- The search opens in a panel with the ground of the page.
- Arrows and the focus mark of an entry have the colour of the text next to them.

In the row, a long name of the club goes on more lines and a long name of a person is cut,
so the entries stay on one line. With too many entries the row goes on a second line. A
submenu that is taller than the screen scrolls, and one near the edge opens to the left.

One submenu is open at a time. Escape closes it and goes back to its button, and a second
Escape closes the menu behind the button. The submenus are lists of links without
`role="menu"`, because that role promises the arrow keys.

`test_theme_contrast.py` measures every entry of both menus, with the colours of the theme
and with the sample colours of a club.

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

## Fonts

The site serves the fonts itself. They are `.woff2` files in the folder of the theme, each
with its licence, and the `[files]` section of the manifest lists both:

```toml
[files]
fonts = ["fonts/montserrat-latin.woff2"]
preload = ["fonts/montserrat-latin.woff2"]
licenses = ["fonts/OFL-montserrat.txt"]
```

- Take only the weights and the characters that the theme uses.
- `preload` is for the fonts of the first screen. The browser asks for them before it
  reads the stylesheet.
- In `@font-face` write `font-display: swap`, and give the family a system font as
  fallback.
- `collectstatic` copies the folder of the theme to `/static/themes/<slug>/`. The old
  stylesheets reach a font with `../../../themes/<slug>/fonts/`.

[THIRD-PARTY.md](../clubcms/THIRD-PARTY.md) has the version, the source and the licence of
the fonts of the project. Add yours there.

## When a theme cannot be used

If the folder is missing or the manifest has an error, the theme is left out and the rest
of the site keeps working:

- The pages use the theme in the `FALLBACK_THEME` setting, `velocity`.
- The admin home shows a notice to the people who can change the site settings, and the
  page of the themes says what is wrong.
- The log has an error with the name of the theme.
- `python manage.py check` gives the warning `core.W003` with the errors of the manifest.

The choice in the site settings does not change, also when somebody saves the other
settings. The theme comes back when its folder is in order and `migrate` or
`sync_themes --apply` has run.

## Use the colours in Python

Some places cannot read the CSS variables of a page, such as an image or an email. They
take the colours from [`theming/resolver.py`](../clubcms/apps/core/theming/resolver.py):

```python
from apps.core.theming.resolver import for_settings

background = for_settings(site_settings).colours["nav-bg"]
```

The keys are the names in the [manifest reference](../clubcms/themes/README.md). Do not
write the colours of a theme in Python code.

### The emails

Every HTML email extends one frame,
[`notifications/emails/base.html`](../clubcms/templates/notifications/emails/base.html): the
notifications, the digest, the newsletter and the messages to the guests of an event. The
frame and its pages read the colours from `look`, which comes from
[`theming/email.py`](../clubcms/apps/core/theming/email.py). The account, contact and privacy
emails are plain text, so they have no colours.

- Write the style in each tag, with `look`: many email programs drop a `<style>` block. Give a
  colour to each link, or the program paints it blue.
- Every text has a contrast of at least 4.5 to 1 with what is behind it. A weak text becomes
  darker or lighter. If the club chose a text that cannot be read on its backgrounds, the
  email is dark text on white.
- The colour of the buttons never changes. If it is weak on the paper, the button has a
  stronger edge.
- The frame says if it is light or dark, so that a program in dark mode does not guess. Some
  programs, such as Gmail, change the colours all the same.
- A letter on the site, in the archive of the newsletter, stays on white paper.
