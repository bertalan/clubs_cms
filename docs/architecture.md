# Architecture

ClubCMS is one Django project with a Wagtail site inside it. It serves the public
pages of a motorcycle club, the members area and the admin. A second process runs
the background tasks. PostgreSQL stores the data, the task queue and the cache.

To install the project, read [INSTALL.md](../INSTALL.md). To run it in production,
read [operations.md](operations.md).

## Apps

The apps live in [`clubcms/apps/`](../clubcms/apps/).

| App | What it owns |
|---|---|
| `core` | Search page, member contributions, demo content, SEO tags, sitemap, feeds, `robots.txt`, PWA files, health check, spam checks for public forms, image helpers, private file storage, themes, [backups](backups.md) |
| `website` | Most page types, StreamField blocks, snippets, site settings, partners and card verification, gallery and photo uploads, newsletter |
| `members` | The user model, membership requests, the members area, the membership card, sign-in forms |
| `events` | Registrations, price tiers, favourites, payments, calendar files, the Stripe webhook |
| `federation` | Partner clubs, imported events, interest and comments on them, the API between clubs, synchronisation |
| `notifications` | Notification queue, push subscriptions, unsubscribe links, notification history |
| `mutual_aid` | Helper list, contact privacy settings, help requests |
| `places` | Places, routes and their stops, map widget |

The event page is `EventDetailPage` in `website`. The registrations that belong to it
are in `events`. The [content model](content-model.md) lists every page type.

## How a request is served

[`clubcms/clubcms/urls.py`](../clubcms/clubcms/urls.py) holds all the routes, in two groups.

Addresses without a language prefix:

- `admin/` is the Wagtail admin, `django-admin/` the Django admin, only for superusers
- `documents/`, `i18n/` (language switch), `health/`
- `robots.txt`, `sitemap.xml`, `manifest.json`, `sw.js`, `offline/`
- `api/federation/`, which answers 404 while the club has the exchange switched off

Every page address starts with a language code, for example `/en/` or `/it/`. The root
`/` redirects to a language. Under the prefix, Django tries the fixed views
first and Wagtail last. The Wagtail route matches anything, so a new view must be
listed above it.

Interactive sections, such as the members area or event registration, are Wagtail
pages with sub-routes (`RoutablePageMixin`). They keep the menu, the address and the
translations of a normal page. Plain Django views remain for files, webhooks and JSON.
The reasons are in the [decision record](decisions/routable-pages.md).

## Settings

`DJANGO_SETTINGS_MODULE` chooses one of the modules in
[`clubcms/clubcms/settings/`](../clubcms/clubcms/settings/):

- `base.py` holds what every environment shares
- `dev.py` turns on `DEBUG` and prints email to the console
- `prod.py` needs a `SECRET_KEY`, forces HTTPS and sends email through SMTP

Secrets and addresses come from environment variables. The names are in
[`.env.example`](../clubcms/.env.example) and
[`.env.prod.example`](../clubcms/.env.prod.example).

Options that an editor may change, such as the theme, the logo or the payment
providers, are in the Wagtail admin. See [site settings](content-model.md#site-settings).

The key of an outside service that staff type there is a `SecretField`, from
[`core/secret_field.py`](../clubcms/apps/core/secret_field.py). The code reads and writes
it as a text, the database holds it encrypted, and a plain `FieldPanel` gives a form that
never sends it back:

```python
s3_secret = SecretField(context="apps.core.backups", blank=True)
```

- `context` gives each use an encryption key of its own. Do not change it later, or what is
  saved cannot be read any more.
- An unreadable key is an empty text, so check that a key is there before you use it.
  `is_unreadable()` tells the two cases apart.
- A query cannot search the field. Only the filter for an empty value works.
- Do not put the value in a message, in a log or in the arguments of a background job.

What the owner of a site needs to know is in
[operations](operations.md#keys-of-outside-services).

In the lists, the details and the forms of the admin Wagtail shows an empty value as None, and a
box as True or False. `YesNoColumn`, `InspectView` and `ReadOnlyPanel`, from
[`core/admin_words.py`](../clubcms/apps/core/admin_words.py), show words.

## Users and permissions

The user model is `members.ClubUser`. Always refer to it with `get_user_model()` or
`settings.AUTH_USER_MODEL`. It holds the profile, the card, the notification
preferences and the privacy choices of the member.

Two rules for every view:

- A view that shows personal data requires sign-in and checks that the data belongs to
  the user who asks.
- To print a name, call `ClubUser.get_visible_name(viewer=request.user)`. The method
  applies the choices of the member and the role of the viewer.

The roles, and what each one can do, are in [features](features/README.md#roles).

Staff work in the Wagtail admin. The Django admin opens only for superusers, whatever permissions
the others have: its forms are the plain ones of the models, without the checks of the Wagtail
admin. The rule is in [`django_admin.py`](../clubcms/apps/members/django_admin.py) and holds for
every page and every model of it, also the ones of the libraries. Who is logged in and is not a
superuser gets a page that says so, with a link to the Wagtail admin.

Two-step verification uses `allauth.mfa`, which has the codes, the passkeys and their
forms. The rules of the site are in
[`two_step.py`](../clubcms/apps/members/two_step.py): who needs it, and whether a session
has passed it. `TwoStepMiddleware` applies them to both admins. A staff function outside
the admins calls `two_step.redirect_to_missing_step()` after its own permission check. A
login that is not one of the allauth pages must extend `StepsLoginView`, which goes
through the allauth login steps before there is a session. How to run it is in
[operations](operations.md#two-step-verification).

## Background tasks

Django-Q2 runs the tasks and keeps its queue in PostgreSQL. Production needs a worker
next to the web process:

```bash
python manage.py qcluster
```

[`docker-compose.prod.yml`](../clubcms/docker-compose.prod.yml) starts it as the
`qcluster` service. The development stack does not start a worker.

The periodic jobs are all in [`schedules.py`](../clubcms/apps/core/schedules.py). Every
`migrate` makes the schedules in the database equal to that list, and removes the jobs of
a function that is off, such as federation. To add a job, add a line to `JOBS`: a test
fails if a function in a `tasks.py` is not in the list. [Operations](operations.md#background-worker)
says what runs and when.

## Cache

The cache is a PostgreSQL table named `django_cache`. `python manage.py createcachetable`
creates it, and [`entrypoint.sh`](../clubcms/entrypoint.sh) runs the command when the
container starts.

All web workers and the task worker read the same table. Any state that two processes
must agree on goes in this cache or in a model. Never keep it in a module variable or in
`LocMemCache`, because each process has its own copy of those.

## Media

- Public media is in `MEDIA_ROOT`. The web server serves it at `/media/`.
- Private media is in `PRIVATE_MEDIA_ROOT`, outside the web server. It has no address: a
  view checks who is asking and sends the file. Use
  [`PrivateMediaStorage`](../clubcms/apps/core/storage.py) for it.

Staff upload documents of the kinds in `KINDS`, in
[`core/document_forms.py`](../clubcms/apps/core/document_forms.py). A document of another kind
that was there before stays, and its title can still change. Documents and images are not in the
Django admin, whose forms would not know these rules nor the limits of the photos: a test keeps
models with a file out of it.

Photos and cover images that wait for approval are private. The PDF, QR code and barcode of
a membership card are built in memory at each request.

## Styles

The CSS has three levels, loaded in this order by
[`templates/base.html`](../clubcms/templates/base.html):

1. [`static/css/base.css`](../clubcms/static/css/base.css): layout, typography, buttons,
   forms
2. `static/css/themes/<name>/main.css`: the look of one theme (`velocity`, `heritage`,
   `terra`, `zen`, `clubs`, `tricolore`)
3. `:root` variables written by the server from the `ColorScheme` snippet

A structural change goes in `base.css`. A change of look goes in all six themes and in
dark mode. Each theme also has a manifest, which will replace level 2 when the
themes share one stylesheet: see [themes](themes.md) and the
[decision record](decisions/independent-themes.md).

The `Theme` table of `core` holds a copy of the manifests and says which themes are on.
`migrate` and `sync_themes` fill it from the folders.
[`theming/resolver.py`](../clubcms/apps/core/theming/resolver.py) reads it once for each
page and decides the theme: the one that a member of the staff is trying in that browser,
then the one of the site, then the fallback. The table is not cached, so all the processes
change together.

## External services

| Service | Used for | When |
|---|---|---|
| SMTP server | All email | Production |
| Stripe, PayPal | Event payments | If enabled in the payment settings |
| Amazon S3 or a compatible service | [Backups](backups.md). It receives encrypted files, and sees their sizes and dates | If a superuser chooses it, off by default |
| Browser push services | Push notifications | If the VAPID keys are set |
| Partner clubs | Events, interest totals and areas of roadside help | If federation is enabled |
| OpenStreetMap | Maps | After "Show the map" |
| Nominatim | Address search. The server asks, never the browser: Nominatim receives the words or a position to about 100 metres, not who searches. The server must reach `nominatim.openstreetmap.org` on port 443 | After somebody presses "Search" or the position button, on the pages of roadside help and in the events and the places of the admin. At most once a second and for one person at a time in the whole site: who comes in the meantime is told to try again. The answers to a text are used again for one day; nothing is kept about a position |
| Cloudflare Turnstile, hCaptcha | Extra check on the contact form, the open form of roadside help and the newsletter subscription. The service receives the IP address of whoever opens one of these pages | If chosen in the site settings, off by default |
| OSV | Known vulnerabilities of the installed libraries. It receives their names and versions, and nothing about the site | Every week, on by default |
| YouTube and other sites | Embedded videos and posts | After "Show the video" or "Show the content" |
| Sites of partner clubs | Images of their events, logos | After "Show the images" |
| wagtail.org | Notice of a new version of Wagtail | When a superuser opens the first page of the admin |

### What a page loads

Opening a page of the site contacts no other site, unless the club turns on the captcha.
There is no field for a tracking code, so the site needs no cookie banner. Scripts, styles, icons and fonts are in this repository.
Their versions and licences are in [THIRD-PARTY.md](../clubcms/THIRD-PARTY.md).

A map, a video or an image of another site waits in a box. The box says who will see the
IP address of the visitor, and has a button and, for maps and videos, a link to the other
site. To add one, use the tags in
[`on_click_tags.py`](../clubcms/apps/core/templatetags/on_click_tags.py) or the template
`includes/on_click.html`. The script is `static/js/on-click.js`.

[`test_no_third_party.py`](../clubcms/apps/core/tests/test_no_third_party.py) opens every
type of page, and the main ones in all the themes. It fails if a page loads something from
another address.

## Tests

Each app keeps its tests in `clubcms/apps/<app>/tests/`. Shared factories are in
[`apps/factories.py`](../clubcms/apps/factories.py), shared fixtures in
[`apps/conftest.py`](../clubcms/apps/conftest.py).

```bash
bash clubcms/scripts/dev.sh test apps/ -q
bash clubcms/scripts/ci.sh
```

The second command runs every check of the project. GitHub Actions runs the same script,
divided in parts that run at the same time.
