# ClubCMS

ClubCMS is a website and member area for clubs and associations. It was written for motorcycle clubs, and other associations can use it too. It is built on Django 6.1 and Wagtail 8, with PostgreSQL.

## What it does

- Public site: home, news, events, gallery, partners, press area, places and routes. Editors build the pages in Wagtail from content blocks.
- Members: registration, profile, privacy settings, membership card with QR code and barcode.
- Events: online registration, price tiers, calendar files, payment by Stripe, PayPal or bank transfer.
- Member content: photos, stories and announcements, published after the staff approves them.
- Mutual aid: members offer roadside help and other members find them on a map.
- Federation: clubs that run ClubCMS can share their events through a signed API.
- Newsletter, written and scheduled in the admin.
- Six themes: Velocity, Heritage, Terra, Zen, Clubs and Tricolore. The choice is a site setting.
- Interface in English, Italian, German, French and Spanish. Pages are translated in the admin.

## Quick start

You need Git and Docker with Docker Compose 2. On a Mac, [Apple container](https://github.com/apple/container) with `jq` works too: the commands are the same.

```bash
git clone https://github.com/bertalan/clubs_cms.git
cd clubs_cms/clubcms
bash scripts/dev.sh up        # the first time it builds the image
bash scripts/dev.sh manage createsuperuser

# Demo content, only on an empty site
bash scripts/dev.sh manage build_demo_db
bash scripts/dev.sh manage load_demo --lang en --primary --flush --apply
```

The site is at <http://localhost:8888/en/> and the admin at <http://localhost:8888/admin/>.

## Documentation

| Page | Content |
|---|---|
| [INSTALL.md](INSTALL.md) | Installation for development and production |
| [docs/backups.md](docs/backups.md) | Copies of the site in the cloud, and how to restore them |
| [docs/operations.md](docs/operations.md) | Settings, updates, worker, backups, commands, tests |
| [docs/architecture.md](docs/architecture.md) | How the project is organised |
| [docs/content-model.md](docs/content-model.md) | Pages, blocks and snippets |
| [docs/i18n-seo.md](docs/i18n-seo.md) | Languages, translated URLs, search engines |
| [docs/themes.md](docs/themes.md) | How a theme is made, and how to check it |
| [docs/features/](docs/features/README.md) | One page for each feature |
| [docs/decisions/](docs/decisions/README.md) | Technical decisions and their reasons |
| [docs/BACKLOG.md](docs/BACKLOG.md) | Planned work |
| [SECURITY.md](SECURITY.md) | How to report a vulnerability in private |
| [clubcms/MANUAL.md](clubcms/MANUAL.md) | Manual for editors and administrators |

The code is in [`clubcms/`](clubcms/). [`idea/theme_examples/`](idea/theme_examples/) holds static HTML pages that show how each theme should look. See them [online](https://bertalan.github.io/clubs_cms/), or clone the repository and open them in a browser.

The specification written before the code is no longer on the branch. The Git tag `spec-v0` keeps it.

## Tests

```bash
bash clubcms/scripts/ci.sh
```

The script runs every check of GitHub Actions in the development container. For one app, run this from `clubcms/`:

```bash
bash scripts/dev.sh test apps/events/ -q --tb=short
```

## Contributing

To report a vulnerability, follow [SECURITY.md](SECURITY.md) and do not open an issue.

1. Work on a branch and open a pull request against `main`. Keep it to one topic.
2. Add a test for each change in behaviour.
3. Write code, comments and source strings in English. Mark every text a visitor sees for translation, with `{% trans %}` in templates and `gettext` in Python.
4. Update the page in `docs/` that describes what you changed.
5. Run `ci.sh` before you push.

## Licence

The code of ClubCMS is released under the [MIT licence](LICENSE). The libraries and fonts of others that it contains keep their own: see [THIRD-PARTY.md](clubcms/THIRD-PARTY.md).

The licence does not cover the photos of the demo. Each one has its own, public domain or Creative Commons Attribution: [credits.csv](clubcms/apps/core/demo/photos/credits.csv) has the authors, the licences and what was changed. If you use a photo with an Attribution licence, name its author. The portraits of the members are drawings made for the project, under the MIT licence.

The PDF of the membership card contains the font Source Sans 3 by Adobe, version 3.052, under the [SIL Open Font License 1.1](clubcms/apps/members/card/fonts/LICENSE.md). The files are the original ones. Their licence reserves the name "Source": a changed copy needs another name.

For hosting, support and custom development: <https://betabi.it>.
