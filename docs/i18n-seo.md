# Languages and SEO

The site speaks English, Italian, German, French and Spanish. `LANGUAGES` in
[`settings/base.py`](../clubcms/clubcms/settings/base.py) is the list, and
`WAGTAIL_CONTENT_LANGUAGES` uses the same one.

Two kinds of text need a translation, and each has its own procedure:

- interface text, written in the code, goes in the `.po` catalogues
- page content, written by editors, goes through wagtail-localize in the admin

## Interface text

English is the source language. Write every string in English and mark it:

- in a template, `{% trans "Register" %}` or `{% blocktrans %}`
- in Python, `_("Register")`; use `gettext_lazy` for models, forms and blocks

The catalogues are `clubcms/locale/<language>/LC_MESSAGES/django.po`. In the English
one, `msgstr` repeats the source string.

A text of Django or Wagtail that they do not have in one of our languages goes in
`apps/core/library_texts.py`, and then in our catalogues, which come before theirs.

### After you change a string

1. Extract the strings. From `clubcms/`:

   ```bash
   make makemessages
   ```

2. Find what is missing. The `fuzzy` entries are guesses made by gettext and Django does
   not show them: correct each one and remove the `fuzzy` mark.

   ```bash
   bash scripts/dev.sh exec msgfmt --statistics -o /dev/null locale/de/LC_MESSAGES/django.po
   bash scripts/dev.sh exec msgattrib --untranslated --no-obsolete locale/de/LC_MESSAGES/django.po
   bash scripts/dev.sh exec msgattrib --only-fuzzy --no-obsolete locale/de/LC_MESSAGES/django.po
   ```

3. Edit the Italian, German, French and Spanish catalogues. Keep the placeholders, such
   as `%(name)s`, exactly as they are in the source. The English one fills itself:

   ```bash
   bash scripts/dev.sh exec sh -c 'cd locale/en/LC_MESSAGES && msgattrib --clear-fuzzy --clear-previous --empty django.po | msgen -o django.po -'
   ```

4. Compile. The `.mo` files are in the repository, so commit them with the `.po` files.

   ```bash
   make compilemessages
   ```

5. Run the catalogue tests.

   ```bash
   bash scripts/dev.sh test apps/core/tests/test_catalog_integrity.py apps/core/tests/test_translated_catalogs.py apps/core/tests/test_i18n_coverage.py -q
   ```

The tests find broken entries, `fuzzy` marks, wrong labels on the most important buttons
and every string that is not in a catalogue or has no text there. No test can tell that a
guess is wrong: read each one before you remove its mark.

### Dates

Each language has its own order: "9 Dec 2026", "9 dicembre 2026", "9. Dezember 2026".
In a template never write the order by hand (`date:"d/m/Y"`), use the name of a format:

| Format | In Italian |
|---|---|
| `DATE_FORMAT` | 9 dicembre 2026 |
| `WEEKDAY_DATE_FORMAT` | mercoledì 9 dicembre 2026 |
| `DATETIME_FORMAT` | mercoledì 9 dicembre 2026 16:30 |
| `SHORT_DATE_FORMAT`, `SHORT_DATETIME_FORMAT` | "9 dic 2026", "9 dic 2026, 16:30" |
| `YEAR_MONTH_FORMAT`, `TIME_FORMAT` | dicembre 2026, 16:30 |

In Python use `date_format(day, "DATE_FORMAT")`, and `timezone.localtime()` first for a
moment. The formats are those of Django, except the few in
[`clubcms/formats/`](../clubcms/clubcms/formats/__init__.py). `test_dates.py` checks the
languages, the templates and the texts in Python.

A month is never a number: 04/03/2026 is 3 April for some readers and 4 March for others. The
short dates follow the CLDR, with the day first in English too: 3 Apr 2026, 3 apr 2026,
3. Apr. 2026, 3 avr. 2026, 3 abr 2026. In English every format has the month in three letters.

A new language needs a file there with `WEEKDAY_DATE_FORMAT`, which Django does not have, and
with the two short formats. If a short name of a month in Django is not the one of the CLDR,
correct it in `formats/locale/`.

## Page content

Each language has its own page tree. In the Wagtail admin:

1. Publish the page in one language.
2. Choose "Translate this page" and pick the languages.
3. Open the new page, translate each segment, then publish it.
4. After a change to the original, choose "Sync translated pages" on it. The translated
   pages then show which segments are new.

The user needs the "submit translation" permission.
[What is translated](content-model.md#what-is-translated) lists the fields that change
with the language and those that stay the same.

A page that has no translation in a language still opens in that language, with its own text:
see [Pages that are not translated](#pages-that-are-not-translated).

### Menu, footer and categories

They are snippets, and their translation works like the one of a page:

1. Open Snippets > Navbars, Footers, News categories, Event categories or Partner categories.
2. In the options of a row choose "Translate", and pick the languages.
3. Open the translation, translate each segment, then publish it.
4. After a change to the original, choose "Sync translated snippets" on it. Until then the other
   languages keep the items they had.

Choose the original in Settings > Site settings > Navigation. The site finds the translation.
What is not translated stays in the language of the original: nothing disappears.

The list of these snippets shows every language, and a filter leaves only one. "Add" makes a new one
in the language of the home page, for the membership plans too. An update gives the same language to
the menus and categories that a site already has.

The field "Parent item" of a menu offers the items of all the menus, in all languages. If you choose
one of a translation, the site puts the item below the same one of its own menu.

When you delete one version of a category, of a menu or of a footer, what uses it takes another
version: the pages keep their category and the site keeps its menu. The page that asks to confirm
says so. To remove a category, delete all its versions: one that is left stays in the filters.
Without another version the site has no menu until you choose one, and the same page warns you.

### Privacy of the translations

Wagtail stores the privacy of a page on one page and applies it to the pages below. Our
code repeats it on the translations:

- A restriction on the original page reaches its translations, the existing and the new
  ones, and follows when staff change or remove it.
- A restriction that staff set on a translation is never changed. When it differs from the
  one of the original, Wagtail asks for both. The privacy dialog of the translation changes
  the one of the staff and has a link to the original page, where the other one is.
- A restriction set only on a translation does not reach the original.
- Staff can open one translation in its privacy settings. It is restricted again when they
  next save the privacy of the original.

`python manage.py restrict_translations` lists the translations more public than their
original page. With `--apply` it restricts them.

It never changes the pages on these lines. Check them by hand, and restrict them in the
admin if they must not be public:

- `original more public, not changed`: a translation is restricted and its original is not.
- `to check by hand, original not known`: a version of a restricted page is more public, and
  nothing in the database says which of the two is the original.

## Addresses

Every page address starts with the language code, English included. The slug of a page is
translated by the editor. The sub-routes that belong to a page class, such as `register/`,
are the same in all languages.

The fixed addresses in `urls.py` are translated through the catalogues when they are
wrapped in `_()`. Italian is the only language with translated segments today, for example
`/it/eventi/calendario.ics`. If you change one of these translations, the links in emails
already sent stop working.

The address `/` follows the browser of the visitor, or the language picked in the menu. The
logo, the breadcrumb, the login and the logout do not use it: they open the home page in the
language of the page.

### The language menu

The menu opens the same place in the other language: also a sub-route such as `register/`,
with the filters and the page number of the address. On an "Access denied" page it opens the
page without the sub-route, which may be one that only takes forms.

### Pages that are not translated

Where a page is not published in the language that a visitor picks, the menu opens the page
all the same. `/de/it/raduno/` is the Italian page `/it/raduno/` with the menu, the buttons,
the forms and the footer in German. The view is in
[`core/views_languages.py`](../clubcms/apps/core/views_languages.py).

- Nothing is written in the database. Wagtail serves the page, so a draft, a private page or a
  section that is off stays closed as at its own address.
- The sub-routes work too, such as `register/` and `ics/`. The links of the page to itself keep
  the menu in the same language, so a visitor fills in the whole registration in German. The
  links to other pages go to their own addresses.
- When the German page is published, the address leads to it.
- Search engines find only the original: the answer has `X-Robots-Tag: noindex`, the canonical
  address is the one of the original, and the sitemap does not list it.
- A page directly below the home page cannot have the code of a language as its slug.

A notice at the top of the content says in which language the text is. It is also on an alias
that Wagtail Localize put in a language with the text of another. Its link, "Ask the staff to
translate this page", opens the email program of the visitor with a message ready. The site
sends and stores nothing. The message goes to "Email for messages from the site", in the Forms
tab of the site settings, or to the public address of the club while that field is empty.
Without both, the notice has no link.

The element with the text of a page has the `lang` of the text, for the screen readers. In a
template write `{% text_lang page %}` inside the tag that holds the title, the introduction or
the body. Where a block has words of the interface, give them `lang="{{ LANGUAGE_CODE }}"`.

A new language needs its sentence in `READING_IN`, in
[`core/languages.py`](../clubcms/apps/core/languages.py).

### Links for search engines

The `hreflang` links, the canonical address and `og:url` come from the same code,
[`core/languages.py`](../clubcms/apps/core/languages.py), and name the same place, with two
differences. They never carry what follows the `?`. For a sub-route that reads something from
the address, such as the signature of a guest, they name only the page above it.

A route whose template gets the page as `page` and not as `self`, such as the forms of the
newsletter, has the `hreflang` links but no canonical address. If it reads something from the
address, such as a letter of the archive, it has neither. The confirm and unsubscribe links of
the newsletter emails are personal, so they have neither too.

## The site search

The search answers in the language of its page. Each event, news article or page comes once,
in that language, and the words are looked for only there. What does not exist in that
language is not hidden: it comes after all the rest, in the main language of the site, with the
name of the language on it. An alias and its page count as one. An alias that Wagtail Localize
put in a language, with the text of another, has the name of that other language on it. Partner
events carry no language, so they are in every search.

The name of its category finds a news article, an event or a partner too: the name in the
language of the page and the one written first. A new name or a new translation counts at once.

A search near a position shows only what has one: events, partner events and places. The nearest
comes first, whatever its language, and the name of the language stays on it. To choose another
distance sends nothing: the button next to the distances does, so who moves with the arrow keys
can pass over the ones in between. The number of results per page has a button for the same
reason, and it starts again from the first page.

## What the pages tell search engines

[`templates/includes/seo_head.html`](../clubcms/templates/includes/seo_head.html) writes
the tags of every page: title and description for social networks, `hreflang` links to
the live translations, canonical address, breadcrumbs, feeds and structured data. The code
is in [`seo_tags.py`](../clubcms/apps/core/templatetags/seo_tags.py) and
[`seo.py`](../clubcms/apps/core/seo.py).

| Page | Structured data |
|---|---|
| `HomePage` | `Organization` |
| `NewsPage` | `Article` |
| `EventDetailPage`, partner event | `Event` |
| `ContactPage` | `ContactPage` |
| `NewsIndexPage`, `EventsPage` | `ItemList` |
| `PlacePage`, `RoutePage` | Types from [`places/schema.py`](../clubcms/apps/places/schema.py) |
| Any other page | `WebPage` |

The `faq` block adds `FAQPage` markup wherever an editor uses it.

These options are in the SEO tab of the site settings:

- "Allow search engine indexing": when it is off, `robots.txt` asks every crawler to stay
  out and every page carries `noindex`. Turn it off on a test site.
- "Allow AI bot crawling": when it is off, `robots.txt` asks the known AI crawlers to stay
  out.
- "Additional robots.txt rules" are added to the file as they are.
- "Canonical domain" replaces the domain of the request in the canonical address.

## Sitemap and feeds

`/sitemap.xml` lists the live public pages of every language. Each entry names its
translations, and `x-default` is the English version, the same as in the tags of the page. A
page without an English version has no `x-default`.

| Feed | Address | Contents |
|---|---|---|
| News, RSS and Atom | `/<language>/feed/rss/`, `/<language>/feed/atom/` | The 20 latest news |
| Events, RSS | `/<language>/feed/events/rss/` | The next 20 events |

## Installable site (PWA)

The site offers itself as an app when the PWA name is set in the site settings.
`/manifest.json` takes the name and colours from there. The icons are the files in
[`static/pwa/`](../clubcms/static/pwa/).

`/favicon.ico`, where browsers look when a page names no icon, leads to the icon of the pages:
the one in the site settings, or the one of the app. Browsers keep the answer for a day.

The service worker, `/sw.js`, stores static files and the offline page, and nothing else.
It answers with the stored copy only for files that have the hash of their content in the
name, as on a live site. In development it asks for every file again.
To make browsers drop the old files, change `CACHE_NAME` in
[`apps/core/views.py`](../clubcms/apps/core/views.py). The service worker also displays
the push notifications.
