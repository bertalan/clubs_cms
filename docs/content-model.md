# Content model

The site content is made of Wagtail pages, StreamField blocks, snippets and site
settings. The classes in the code are the reference: this page lists them and explains
the rules between them.

## Page types

"One" means one in each language: "Add child page" offers the type only while the home page
of that language does not have it. The rule is `OnePerLanguageMixin`, in
[`core/sections.py`](../clubcms/apps/core/sections.py). The copy in another language comes
from the "Translate this page" action. A section added by hand in a second language becomes
the translation of the first one, so the language menu connects the two.

### Sections with child pages

| Section | How many | Child pages | Defined in |
|---|---|---|---|
| `HomePage` | one, below the root | the sections | `website` |
| `AboutPage` | one | `BoardPage` | `website` |
| `NewsIndexPage` | one | `NewsPage` | `website` |
| `EventsPage` | one | `EventDetailPage` | `website` |
| `PartnerIndexPage` | one | `PartnerPage` | `website` |
| `PlaceIndexPage` | one | `PlacePage`, `RoutePage` | `places` |
| `ContributionsPage` | one | `ContributionPage` | `core` |

`HomePage` accepts every page type that has it among its parents: these sections and the ones
below. The demo loader (`load_demo`) creates them all. The text of its `SaleConditionsPage` is
an example without any value, and says so in its title and first line: each club writes its
own.

### Sections without child pages

| Section | How many | Defined in |
|---|---|---|
| `GalleryPage`, `ContactPage`, `PrivacyPage`, `PressPage` | one of each | `website` |
| `MembershipPlansPage`, `EventsAreaPage`, `SaleConditionsPage` | one of each | `website` |
| `TransparencyPage` | no limit | `website` |
| `NewsletterPage` (only below `HomePage`) | one | `website` |
| `MembersAreaPage` | one | `members` |
| `FederationInfoPage` | one | `federation` |
| `SearchPage` | one | `core` |
| `NotificationsPage` (only below `HomePage`) | one | `notifications` |
| `MutualAidPage` | one | `mutual_aid` |

`EventsAreaPage`, `EventDetailPage`, `GalleryPage`, `NewsletterPage`, `MembersAreaPage`,
`FederationInfoPage`, `NotificationsPage`, `MutualAidPage` and `ContributionsPage` have
sub-routes. Look for `@route` in the class to see them.

Most page classes are in
[`website/models/pages.py`](../clubcms/apps/website/models/pages.py).

### The privacy page

`PrivacyPage` has two parts.

- The club writes its own text in the body: who is responsible, what the data are for, what
  people can ask. The name of the club, the email address and the postal address come from
  Site Settings. While the text, the name, the email address or the page itself is missing,
  the home page of the admin says so to the staff who can add it.
- The site writes which data it collects and how long it keeps them, in
  [`website/collected_data.py`](../clubcms/apps/website/collected_data.py). An entry appears
  while its function is on: a setting, or a published page of its type. When a function is
  turned off, the entry stays as long as the site holds data of it, and says so. The times
  come from the settings and from the constants of the jobs that delete.

These rules keep the page true:

- A new function that collects data needs an entry in `all_entries`, with its tables. A test
  fails if a table in the file that a member downloads (`members/export.py`) has none.
- Never write a number in a text. Import it from the job that deletes.
- A form that collects personal data has `{% privacy_link %}`, from `website_tags`, next to
  its button. `website/tests/test_privacy_links.py` reads every template with a POST form: a
  form without the link goes in its list, with the reason.
- The texts say what the program does. They give no legal advice and name no law: what the
  club must declare is for the club to write.

## StreamField blocks

[`website/blocks/__init__.py`](../clubcms/apps/website/blocks/__init__.py) builds the
lists of blocks that the pages use.

| Group | Blocks |
|---|---|
| `HERO_BLOCKS` | `hero_slider`, `hero_banner`, `hero_countdown`, `hero_video` |
| `CONTENT_BLOCKS` | `rich_text`, `cards_grid`, `cta`, `stats`, `quote`, `timeline`, `team_grid`, `newsletter_signup`, `alert`, `partners_grid`, `table`, `testimonials`, `featured_pages`, `faq`, `pricing_table`, `counter_up`, `social_feed` |
| `MEDIA_BLOCKS` | `image`, `gallery`, `video_embed`, `document`, `document_list`, `map` |
| `LAYOUT_BLOCKS` | `accordion`, `tabs`, `two_columns`, `section`, `divider`, `spacer` |
| `ROUTE_BLOCKS` | `route` |

| List | Contents | Used by |
|---|---|---|
| `BODY_BLOCKS` | content, media, layout | Most pages with a body |
| `HOME_BLOCKS` | hero, then body | `HomePage` |
| `NEWS_BLOCKS` | body, `news_gallery` | `NewsPage` |
| `EVENT_BLOCKS` | body, `route`, `event_gallery`, `event_map` | `EventDetailPage` |

What an editor chooses in a block is in a `data-` attribute of its template, and `base.css`
gives it the same meaning in every theme:

- `cta`, background: "Dark" and "Light" are two tones of the main colour of the site.
  "Image" is dark until it has a photo. On a photo, every background gets a dark layer.
- `hero_banner`, overlay: "Dark" is the layer of the theme. "Light", "Gradient" and "None"
  show the photo in its real colours, and keep the text readable on any photo: on "None"
  the text has a dark box. In Zen the text is always on its card.
- `hero_banner`, text position: the same in every theme. The other heroes have the position
  of the theme.
- `hero_banner` and `hero_slider`, height: at least that part of the screen, more if the text
  needs it. A new one has "Height of the theme": one value for each theme, in `--hero-height`
  of its `main.css` and in its `theme.toml` (`clubs` has a lower one for phones). The ones
  made before this was the default keep the height that they had. On a phone a full screen is
  the part that the bars of the browser leave in sight.

`MutualAidPage` accepts only `emergency_contact`. Newsletters use `NEWSLETTER_BLOCKS` from
[`blocks/email.py`](../clubcms/apps/website/blocks/email.py), which render to HTML that
email programs understand.

An address written by hand, in a block, a menu or a page, goes through
[`website/links.py`](../clubcms/apps/website/links.py). It takes an address of this site without
its domain (`/events/`, `/media/documents/ride.mp4`, `#contacts`) or a whole one with `http://` or
`https://`, and its message says so when it refuses one. The button of a newsletter takes the same,
except `#contacts`, and the email gets the whole address. Use `LinkBlock` or `LinkField` for a new
field. Only what is always on another site stays a `URLField`: social networks, partners, the web
site of a place.

The coordinates of an event, of a place, of a partner, of a map or of a stop of a route in the
text, of a member who offers roadside help, and of the centre of the map (Site settings, Map)
have to exist, or the form does not save them and says what it expects: without them the map
would be missing and nobody would see why. A place and a partner need both numbers or none. An
old mistake does not stop who changes something else, except in the text of a page: a block
cannot tell it from a new one. An old event or centre with such a mistake counts as one without
a position. The rule is in [`core/positions.py`](../clubcms/apps/core/positions.py). In the form
of an event and of a place staff can also search an address, or click on a map.

A button with a text and no link is not on the page. The page can be saved, and the panel names
the buttons that visitors do not see.

A draft and its preview show a block as soon as somebody adds it, so a template has to work with
no picture, no number and no text. `test_empty_blocks.py` tries every block of every model.

Most section blocks share `BlockSettings` from
[`blocks/common.py`](../clubcms/apps/website/blocks/common.py): anchor, extra classes,
background and padding. The templates are in
[`templates/website/blocks/`](../clubcms/templates/website/blocks/).

To add a block, write the class and the template, add it to the right group, create the
migration and style it in `base.css` and in the six themes.

## Snippets

| App | Snippets |
|---|---|
| `website` | `ColorScheme`, `Navbar`, `Footer`, `FAQ`, `Testimonial`, `NewsCategory`, `EventCategory`, `PhotoTag`, `PartnerCategory`, `PressRelease`, `BrandAsset`, `AidSkill`, `Product` |
| `federation` | `FederatedClub`, `ExternalEvent` |
| `mutual_aid` | `AidRequest` |
| `places` | `PlaceTag` |

- `Product` is a membership type. It sets the price, how long the membership lasts and
  which rights it gives. See [membership](features/membership.md).
- `ExternalEvent` records come from the federation. The admin does not create them by hand.
- `Navbar` items can have one level of children. An item with a page shows the title of
  that page in the language of the visitor. The label is used only without a page.
- `AidSkill` exists in the admin, but no page uses it yet.

## Site settings

Settings belong to one Wagtail site. Both models are in
[`website/models/settings.py`](../clubcms/apps/website/models/settings.py).

`SiteSettings` has the tabs General, Theme, Branding, Contact, Social, Navigation, PWA,
Forms, Map, SEO, Analytics and GitHub. In Contact the club can also write its legal name and
its tax number, as it wants them shown: what is filled in stands at the bottom of every page.
The legal name is also in the [confirmation of a payment](features/events.md#payments). The site
checks neither.

Two fields hold an email address of the club, and they do different things:

- "Email", in the Contact tab, is the public address. The site shows it to everybody, and the
  emails that members receive name it.
- "Email for messages from the site", in the Forms tab, only receives: the messages of the
  contact form and the requests to translate a page. No page shows it. While it is empty these
  messages go to the public address. In the code read `SiteSettings.inbox`, which decides.

### Email addresses on public pages

No public page has an email address in clear, because programs collect them. The visitor reads
"Show the email", a button. A click, a touch, Enter or the space bar puts the address in its
place, and then it is a normal email link. In a template write `{% hidden_email club.email %}`, from
[`hidden_email_tags.py`](../clubcms/apps/core/templatetags/hidden_email_tags.py):

- The page holds the address in base64, and
  [`hidden-email.js`](../clubcms/static/js/hidden-email.js) decodes it when a person acts.
- Without JavaScript the link goes to the form of the contact page. A site without that page
  spells the address: "info [at] club [dot] example".
- The structured data for search engines has the phone number and no email address.

The addresses that staff write inside a text are hidden too, when the page is shown. What they
saved does not change. Templates of public pages extend
[`base_public.html`](../clubcms/templates/base_public.html), which puts the page inside
`{% hide_addresses %}`; the code is in
[`hidden_addresses.py`](../clubcms/apps/core/hidden_addresses.py).

- An address in a text becomes the same button. An email link keeps its words, and shows the
  address after them: "Write to the treasurer (anna@club.example)".
- Where a link cannot be, the address is spelled: in another link, in a button, in the
  description of a photo, in the descriptions for search engines, in the feeds and in the
  calendar files.
- Emails stay as they are, newsletters too. The page of a newsletter on the site is a public
  page: it hides the addresses, and its buttons keep the look they have in the email.

`test_hidden_emails.py` opens a page of every type, with an address in every text and in every
block, and looks for addresses in clear. The card and
the pages of roadside help need a sign-in, and keep the plain link.

`PaymentSettings` holds the payment mode (test or live), Stripe, PayPal and the bank
transfer details. It is a separate model so that its permission can go to different
people.

## Collections and gallery

`GalleryPage.root_collection` points to a Wagtail collection. Each direct child
collection that contains at least one image becomes a public album. Without a root
collection the page shows no albums.

The approval of a member photo puts it into the album of its event. The site makes the album the
first time, with the title of the event in the language of the gallery page, or takes the one
with that name that the staff already made. The staff can rename an album: `PhotoAlbum` links it to the
event and to all its translations. An album deleted, or moved out of the root collection, is made
again at the next approval. Without a root collection the photo stays in the "Root" collection of
the library, and the moderator reads a warning.

A load of the demo gives its gallery pages the collection "Demo gallery", with albums made of the
demo photos. The languages share the albums, whose names are in the main language of the site. If one
of the pages already has a root collection, the load gives the same one to the others.

Other texts of the demo exist once too: press releases, partner clubs, newsletters, hours and
description of the club. The pages show the version of the demo data in their own language, through
the filter `in_current_language`. A text that somebody changes stays as written. The categories are
not among them: the load gives each one a translation, as staff do in the panel, and adds the missing
ones to a demo that has them in one language only.

## What is translated

The project uses the default rules of wagtail-localize.

- Pages: text, rich text, StreamField text and the slug have one version per language.
  Numbers, dates, images, links and categories stay the same in all languages.
- `Product`: name, slug and description are translated. Price, rights and validity are shared.
- `Navbar` and `Footer`: the labels of the items without a page, and the description, the
  copyright text and the address of the footer. An item with a page needs no translation, because
  it shows the title of the page. The site settings name one menu and one footer: each page shows
  them in its language or, without that translation, as they are.
- `NewsCategory`, `EventCategory` and `PartnerCategory`: name and description. The slug is shared,
  so `?category=rally` is the same filter in every language, and no other category can have it in
  any of them. A category and its translations are
  one category: it appears once in the filters, with its first name where the translation is
  missing. A page can point to any of them, and the translation of a page keeps the category of
  the original. Use `objects.in_page_language()` for a list, `objects.with_slug()` for a filter
  and the tag `{% category_name page.category %}` for a name.
- All the other snippets and the settings are shared by all languages.

The full procedure is in [languages and SEO](i18n-seo.md).
