# Planned work

The packages are listed in the order in which they will be done. Each one is released on its own. The order can change.

## 1. Platform and everyday features

- **PK-02 Everyday features.** The page models move from one long file to smaller modules. Nothing changes on the site.
- **PK-03 Platform.** The last Ruff rules (F401, F541 and F841) in `ci.sh`.

## 2. Theme foundation, simplification, privacy

- **PK-05 Theme foundation.** A theme page in the admin lists, previews and selects the themes, and turns them on or off. Checks for accessibility (WCAG 2.2, level AA) start with this package and stay in every release.
- **PK-06 Simplification.** The blocks, fields and models that nothing uses yet get completed, such as reactions and comments on news and events. Every model is managed from the Wagtail admin.
- **PK-07 Privacy tools.** Members get more choices about their own data, and clubs get more help with their privacy page.

## 3. New theme core, events

- **PK-08 Theme core and first two themes.** One stylesheet for the structure, shared by all themes, and a starter theme to copy. Zen and Clubs are the first to use it. Administrators can upload a theme as a ZIP file.
- **PK-09 Events.** Export of the participants, more choices for prices, and guides in the admin for organisers.

## 4. The other themes

- **PK-10 Remaining themes.** Heritage, Terra, Velocity and Tricolore move to the new core, one release each. The old stylesheets are removed, real previews replace the static examples, and the site gets an accessibility page.

## By calendar

- **PK-11 Long-term support versions.** Wagtail 8.2, then Wagtail 8.3 LTS. Django 6.2 LTS follows when Wagtail supports it.

## Done

- **PK-04 Living documentation.** This `docs/` folder replaces the old specification.
- **PK-02**, one part: all membership numbers have the same format.
