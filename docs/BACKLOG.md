# Planned work

The packages are listed in the order in which they will be done. Each one is released on its own. The order can change.

## 1. Documentation

- **PK-04 Living documentation.** This `docs/` folder replaces the old specification.

## 2. Platform and everyday features

- **PK-03 Platform, first part.** Wagtail 8.1.
- **PK-02 Everyday features.** One format for membership numbers, and smaller modules for the page models.
- **PK-03 Platform, second part.** Separate dependency lists for production and development, a smaller Docker image, and the last Ruff rules (F401, F541 and F841) in `ci.sh`.

## 3. Theme foundation, simplification, privacy

- **PK-05 Theme foundation.** Each theme becomes a folder with a manifest. A theme page in the admin lists, previews and selects the themes, and turns them on or off. Checks for accessibility (WCAG 2.2, level AA) start with this package and stay in every release.
- **PK-06 Simplification.** Unused blocks, fields and models go away. Every model is managed from the Wagtail admin.
- **PK-07 Privacy tools.** More options for clubs and members.

## 4. New theme core, events

- **PK-08 Theme core and first two themes.** One stylesheet for the structure, shared by all themes, and a starter theme to copy. Zen and Clubs are the first to use it. Administrators can upload a theme as a ZIP file.
- **PK-09 Events.** Export of the participants and a guide for organisers.

## 5. The other themes

- **PK-10 Remaining themes.** Heritage, Terra, Velocity and Tricolore move to the new core, one release each. The old stylesheets are removed, real previews replace the static examples, and the site gets an accessibility page.

## By calendar

- **PK-11 Long-term support versions.** Wagtail 8.2, then Wagtail 8.3 LTS. Django 6.2 LTS follows when Wagtail supports it.
