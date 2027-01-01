# ClubCMS - User Manual

## Table of Contents

1. [Getting Started](#1-getting-started)
2. [Installation](#2-installation)
3. [Admin Panel Overview](#3-admin-panel-overview)
4. [Site Settings](#4-site-settings)
5. [Managing Pages](#5-managing-pages)
6. [News & Articles](#6-news--articles)
7. [Events](#7-events)
8. [Gallery](#8-gallery)
9. [Partners](#9-partners)
10. [Snippets (Navbar, Footer, Categories)](#10-snippets)
11. [Members & Membership](#11-members--membership)
12. [Notifications](#12-notifications)
13. [Federation](#13-federation)
14. [Demo Data](#14-demo-data)
15. [Troubleshooting](#15-troubleshooting)

---

## 1. Getting Started

ClubCMS is a content management system built on Wagtail 8 and Django 6.1, designed specifically for motorcycle clubs. It provides:

- **Page management**: Homepage, About, News, Events, Gallery, Contact, Privacy, Transparency, Press, Partners
- **Member management**: Registration, membership cards with QR/barcode, profiles
- **Event system**: Registration, pricing tiers, early bird discounts, waitlists, ICS export
- **Notification system**: Email, push notifications, digest
- **Federation**: Inter-club event sharing with HMAC-signed API
- **Mutual aid**: Member-to-member roadside assistance network
- **6 themes**: Velocity, Heritage, Terra, Zen, Clubs, Tricolore
- **5 languages**: Italian, English, German, French, Spanish
- **SEO**: JSON-LD structured data, sitemaps, RSS feeds

---

## 2. Installation

See [INSTALL.md](../INSTALL.md) for development and production, and [docs/operations.md](../docs/operations.md) for settings, updates and backups.

---

## 3. Admin Panel Overview

Access the Wagtail admin at `/admin/`. The sidebar provides:

| Section | Description |
|---------|-------------|
| **Pages** | Content tree: all site pages |
| **Images** | Upload and manage images |
| **Documents** | Upload and manage documents |
| **Snippets** | Reusable content blocks (navbar, footer, categories, etc.) |
| **Settings** | Site-wide configuration |

### Logging in

After the password the site asks for a second step: a code from an app on your phone, or a passkey (fingerprint, face, PIN or security key). A stolen password is then not enough to enter the admin.

The first time, the site takes you to the page **Two-step verification**:

1. Choose **Set up an app** or **Add a passkey**, and write your password again when the site asks.
2. For the app: scan the QR code with an authenticator app or a password manager, then write the code it shows. If you cannot scan, copy the key written below it.
3. For the passkey: press the button and follow the browser.
4. The site shows ten recovery codes, only this once. Print them, or save them in a password manager. Keep them away from the password.

You can have both methods, and more than one passkey. A second method saves you when a phone breaks.

If you do not have the phone, write a recovery code in place of the app code. Each one works once. If you have lost the codes too, ask an administrator to reset the second step; they will call you to make sure that it is you. The site sends you an email at every change.

To change a method or make new codes, open **Settings** in your account menu, then **Two-step verification**. The administrator of the server finds the details in [docs/operations.md](../docs/operations.md#two-step-verification).

### Page Tree Structure

```
Home (Moto Club Aquile Rosse)
├── Chi Siamo (About)
│   └── Consiglio Direttivo (Board)
├── News (Index)
│   ├── Article 1
│   ├── Article 2
│   └── ...
├── Eventi (Events Index)
│   ├── Event 1
│   ├── Event 2
│   └── ...
├── Galleria (Gallery)
├── Contatti (Contact)
├── Privacy Policy
├── Trasparenza (Transparency)
├── Area Stampa (Press)
└── Partner (Index)
    ├── Partner 1
    └── ...
```

---

## 4. Site Settings

Navigate to **Settings → Site Settings** in the admin. Configuration is organized in tabs:

### General Tab
- **Site name**: Displayed in header and meta tags
- **Tagline**: Short description shown in the header
- **Description**: Default SEO meta description
- **Card number prefix**: First part of new card numbers (`AQR` by default)

### Theme Tab
- **Theme**: Choose one of the themes that are on. **Settings → Themes** shows them all, lets you try one without changing the site for the others, and turns them on or off
  - `Velocity` - Modern, dynamic design
  - `Heritage` - Classic, vintage feel
  - `Terra` - Natural, earth tones
  - `Zen` - Minimal, clean layout
  - `Clubs` - Bold, club-oriented
  - `Tricolore` - Italian tricolor accent
- **Light or dark**: `Light`, `Dark` or `Automatic`. With `Automatic` the phone or the computer of each visitor decides. With a colour scheme, `Light` and `Dark` follow the **Dark mode** of the scheme
- **Colour scheme**: Select a predefined color palette
- **Colour scheme of the dark version**: Only for `Automatic`, the palette for visitors in dark mode. Leave empty to keep the dark colours of the theme

### Branding Tab
- **Logo**: Main site logo
- **Logo (dark)**: Alternative logo for dark backgrounds
- **Favicon**: Browser tab icon

### Contact Tab
- Phone, email, certified email, address, opening hours
- **Certified email (PEC)**: optional, shown on the contact page only
- **Email** also receives the messages sent from the contact page. Reply to one of these
  emails to answer the visitor.
- The site keeps a copy of each message for 90 days, then deletes it. The copies are under
  **Contact messages** in the sidebar, with a column that says if the email left. Only
  superusers see them, and the groups that have the permission "Can view Contact message" in
  **Settings > Groups**. To delete a message earlier, for example because the visitor asks for
  it, the group also needs "Can delete Contact message".
- If the email is empty, the contact page shows a notice in place of the form. A message
  that cannot be sent leaves an error in the server log, without the text of the message.

### Social Tab
- URLs for Facebook, Instagram, Twitter/X, YouTube, LinkedIn, TikTok

### Navigation Tab
- **Navbar**: Select which navigation menu to use
- **Footer**: Select which footer to use

### PWA Tab
- Progressive Web App configuration (name, icons, colors)

### Forms Tab
- **CAPTCHA provider**: `Honeypot` (default, no external service), `Cloudflare Turnstile` or
  `hCaptcha`. It works on the contact form, on the open form of roadside help and on the
  newsletter subscription.
- **Site key** and **secret key**: copy both from the dashboard of the service, after you add
  the domain of the site there. The site does not show a saved secret key again: leave the
  field empty to keep it. When you save, the site asks the service about the secret key.
  hCaptcha does not report a wrong one at this point, so send yourself a message from the
  contact page after every change of the keys.

Turnstile and hCaptcha are external services. The browser of everyone who opens the contact
page or the subscription page contacts them, so they receive the visitor's IP address, also if
the visitor sends nothing. Say so in your privacy policy before you turn one on. Our server
does not send them the address or the text of the form. The sign-up box on the other pages
loads nothing external: it leads to the subscription page.

The protections of the site stay on in every case: a hidden field, a minimum time of three
seconds and, on the contact form, five messages an hour for each address. If the external
service does not answer or refuses the secret key, the form works with these protections
alone, and the server log has an error. A visitor who does not pass the check, or has
JavaScript turned off, reads a message and can contact the club in another way, so keep a
phone number or an address on the contact page. Unsubscribing never asks for the check.

### Map Tab
- **Routing service**: OpenStreetMap (default), Google Maps, or Mapbox
- API key (for Google/Mapbox)
- Default map center coordinates and zoom level

---

## 5. Managing Pages

### Creating a New Page

1. In the admin sidebar, click **Pages**
2. Navigate to the parent page
3. Click **Add child page**
4. Select the page type
5. Fill in the fields
6. Click **Publish** (or **Save Draft** to continue later)

### Page Types

| Type | Location | Description |
|------|----------|-------------|
| `HomePage` | Root | Main landing page (max 1) |
| `AboutPage` | Under Home | About us page (max 1) |
| `BoardPage` | Under About | Board/team members |
| `NewsIndexPage` | Under Home | News listing (max 1) |
| `NewsPage` | Under News Index | Individual articles |
| `EventsPage` | Under Home | Events listing (max 1) |
| `EventDetailPage` | Under Events | Individual events |
| `GalleryPage` | Under Home | Photo gallery (max 1) |
| `ContactPage` | Under Home | Contact form (max 1) |
| `PrivacyPage` | Under Home | Privacy policy (max 1) |
| `SaleConditionsPage` | Under Home | Conditions of sale, accepted by who registers for an event with a price (max 1) |
| `TransparencyPage` | Under Home | Transparency docs (max 1) |
| `PressPage` | Under Home | Press office (max 1) |
| `PartnerIndexPage` | Under Home | Partners listing (max 1) |
| `PartnerPage` | Under Partners | Individual partners |

### StreamField Body Content

Most pages feature a **Body** field using Wagtail's StreamField editor. Available block types:

**Content Blocks:**
- `Rich Text` - Standard formatted text with headings, lists, links
- `Cards Grid` - Grid of cards (2-4 columns)
- `CTA` - Call-to-action section with button
- `Stats` - Statistics/numbers display
- `Quote` - Blockquote with author
- `Timeline` - Chronological timeline
- `Team Grid` - Team member profiles
- `Newsletter Signup` - Newsletter subscription form
- `Alert` - Alert/notice banner

**Media Blocks:**
- `Image` - Single image with alignment options
- `Gallery` - Image gallery grid with lightbox
- `Video Embed` - YouTube/Vimeo embed
- `Document` - Single downloadable file
- `Document List` - Multiple downloadable files
- `Map` - Interactive map (OpenStreetMap)

**Layout Blocks:**
- `Accordion` - Expandable panels (FAQ style)
- `Tabs` - Tabbed content sections
- `Two Columns` - Side-by-side layout
- `Section` - Full-width wrapper with background
- `Divider` - Visual separator
- `Spacer` - Vertical whitespace

**Event-specific Blocks:**
- `Route` - Motorcycle route with waypoints on a map
- `Event Gallery` - Photo gallery for events
- `Event Map` - Location map for events

---

## 6. News & Articles

### Creating a News Article

1. Navigate to **Pages → Home → News**
2. Click **Add child page → News Page**
3. Fill in:
   - **Title**: Article headline
   - **Cover image**: Featured image for listings
   - **Intro**: Short summary (displayed in listings)
   - **Display date**: Publication date
   - **Category**: Select from predefined categories
   - **Tags**: Add relevant tags
   - **Body**: Article content using StreamField blocks
4. Click **Publish**

### News Categories

Manage categories under **Snippets → News categories**:

| Category | Color | Use |
|----------|-------|-----|
| Club News | Red | Club announcements, internal news |
| Events Recap | Green | Reports from past events |
| Motorcycle World | Purple | Industry news, community |
| Technical | Blue | Maintenance tips, reviews |

### SEO for News

On the **Promote** tab of each article:
- **Slug**: URL path (auto-generated from title)
- **Search description**: SEO meta description
- **Show in menus**: Include in navigation if needed

---

## 7. Events

### Creating an Event

1. Navigate to **Pages → Home → Eventi**
2. Click **Add child page → Event Detail Page**
3. Fill in the **Content** tab:
   - **Title**: Event name
   - **Cover image**: Event banner
   - **Intro**: Short description for listings
   - **Start/End date**: Event schedule
   - **Location**: Name, address, coordinates (lat,lng)
   - **Category**: Rally, Touring, Social, Track Day, or Charity
   - **Body**: Full event description

4. Fill in the **Registration** tab:
   - **Registration open**: Toggle to enable/disable
   - **Registration deadline**: Cutoff date
   - **Max attendees**: places for people. The registrant, each guest and the passenger take one each. 0 = unlimited
   - **Allow guest registration**: if off, only people who sign in can register
   - **Base fee**: Standard price in EUR
   - **Early bird discount**: Percentage discount
   - **Early bird deadline**: When early bird pricing ends
   - **Member discount**: Percentage discount for club members

### Event Pricing Logic

The system automatically calculates prices:

```
Standard price: base_fee
Time discount:  the higher of early bird (until its deadline) and active pricing tier
Member price:   base_fee * (1 - member_discount/100)
Both combined:  base_fee * (1 - (time_discount + member_discount)/100)
```

The early bird and the pricing tier do not add up: the higher one applies, then the member discount is added. For example, a 20% early bird, a 5% tier and a 10% member discount give 30% off.

The event page, the registration form, the amount charged and the emails use the same price, rounded to the cent. If the price changes while the form is open, the member sees the new price before confirming.

### Event Features

- **Waitlist**: A group larger than the places left joins the waitlist and pays nothing until there is a place. When someone cancels, the places go to the waitlist. A full event is closed
- **ICS Export**: Members can download calendar files
- **Route Maps**: Add motorcycle routes with waypoints
- **Countdown**: Homepage hero block can show countdown to next event

---

## 8. Gallery

### Setting Up the Gallery

The Gallery page displays images organized by **Wagtail Collections** (albums).

1. Go to **Settings → Collections**
2. Create a collection for the gallery (e.g., "Gallery") and, inside it, one collection for each album (e.g., "Raduno 2024", "Track Day Franciacorta")
3. Upload images to the desired album via **Images → Add images**
4. Edit the Gallery page and choose the gallery collection as **Root collection**: without it the page shows no albums

An approved photo of a member goes by itself into the album of its event. The site makes that album if it is missing. Photos without an event go into the "Member photos" album.

### Image Upload from Admin

1. Go to **Images** in the admin sidebar
2. Click **Add images**
3. Drag and drop or select files
4. Assign each image to a collection
5. Add tags and titles

---

## 9. Partners

### Adding a Partner

1. Navigate to **Pages → Home → Partner**
2. Click **Add child page → Partner Page**
3. Fill in:
   - **Title**: Partner/sponsor name
   - **Logo**: Partner logo image
   - **Category**: Main Sponsor, Technical, or Media Partner
   - **Intro**: Short description
   - **Body**: Full partner description
   - **Website, Email, Phone, Address**: Contact details
   - **Social URLs**: Partner's social media links
   - **Featured**: Show prominently
   - **Show on homepage**: Display on the home page
   - **Partnership dates**: Start and end dates

### Partner Categories

Manage under **Snippets → Partner categories**. Default categories:
- **Main Sponsor** - Primary sponsors
- **Technical Partner** - Service/product partners
- **Media Partner** - Press and media partners

---

## 10. Snippets

Snippets are reusable content pieces managed under **Snippets** in the admin.

### Navbar

Create and manage navigation menus:
1. Go to **Snippets → Navbars**
2. Add/edit a navbar
3. Add **Menu items** with:
   - Label (display text)
   - Link page (internal) or External URL: the address of another site, or one of this site that starts with `/`. Prefer the page, because the link follows it if its address changes
   - Is CTA (render as a button)
4. Assign the navbar in **Settings → Site Settings → Navigation**

### Footer

Create and manage footers:
1. Go to **Snippets → Footers**
2. Add description, copyright, contact details
3. Add **Menu items** (links to internal pages)
4. Add **Social links** (Facebook, Instagram, YouTube, etc.)
5. Assign in **Settings → Site Settings → Navigation**

### Colour Schemes

Create custom color palettes:
1. Go to **Snippets → Colour schemes**
2. Define colors: primary, secondary, accent, surface, text
3. Turn on **Dark mode** if the background is dark
4. Assign in **Settings → Site Settings → Theme**

### Other Snippets

| Snippet | Purpose |
|---------|---------|
| **News categories** | Organize news articles |
| **Event categories** | Organize events (Rally, Touring, etc.) |
| **Partner categories** | Organize partners/sponsors |
| **Photo tags** | Tag gallery images |
| **Products** | Membership tiers with pricing and privileges |
| **FAQs** | Frequently asked questions |
| **Testimonials** | Member quotes/reviews |
| **Press releases** | Press office content |
| **Brand assets** | Downloadable logos, fonts, templates |
| **Aid skills** | Mutual aid skill categories |

---

## 11. Members & Membership

### Member Registration

Members register through the site's registration form, where they declare to be at least 18 years old. The member's **Personal** tab shows the day of the declaration, or "No declaration" for who was there before or was added by staff. After registration:
1. Email verification is sent
2. Profile can be completed (personal data, motorcycle info)
3. Membership card with QR code and barcode is generated

Every new card gets the prefix, the year and the next number, for example `AQR-2026-0001`; each year starts again from 0001. Numbers already given never change and are never given to someone else.

### Managing Members (Admin)

Go to **Snippets → Club users** (or the Members section):
- View all registered members
- Edit profiles, membership dates, card numbers
- Manage membership products
- Export member data

### Two-Step Verification

Any member can turn it on from **Settings** in the account menu; nobody has to. Who can enter the admin needs it, unless the server says otherwise.

A superuser sees in the member's **Personal** tab whether it is on. **Reset two-step verification** removes the app, the passkeys and the recovery codes of a person who has lost them. Call the person first: the request may come from whoever has stolen the password. The person gets an email, and the reset stays in the history of the member.

### Membership Products

Products define membership tiers. Manage under **Snippets → Products**:

| Product | Price | Privileges |
|---------|-------|-----------|
| Socio Ordinario | €50 | Events, gallery upload |
| Socio Sostenitore | €30 | Events, 10% discount |
| Socio Premium | €100 | All privileges, 20% discount |

Each product has privilege flags:
- `grants_events` - Event registration access
- `grants_upload` - Gallery upload permission
- `grants_discount` - Event fee discounts
- `discount_percent` - Discount percentage

### Member Card

Each member gets a card with:
- Club name and logo
- Member name and photo
- Card number and membership dates
- **QR code**: Contains vCard data for contact sharing
- **Barcode**: Code128 format for scanning at events

---

## 12. Notifications

### Notification Types

The system supports:
- **Email**: Direct email notifications
- **Push**: Browser push notifications (PWA)
- **Digest**: Bundled notifications (daily/weekly)

### Notification Events

| Event | Trigger |
|-------|---------|
| New event published | When an event page goes live |
| Event reminder | Before event start date |
| Membership expiry | Before membership expires |
| News update | When a news article is published |

### Managing Notifications

Admin panel shows the notification queue with status, recipient, and delivery info.

Members control their preferences in their profile:
- Email notifications on/off
- Push notifications on/off
- Digest frequency: Immediate, Daily, Weekly
- Per-category toggles (news, events, membership, partners)

---

## 13. Federation

### What is Federation?

Federation allows multiple clubs to share events and coordinate activities through a secure API. Each club maintains its own independent CMS but can:
- Share events with partner clubs
- Display partner events to members
- Enable cross-club event interest/comments
- Coordinate mutual aid networks

### Setting Up Federation

1. Switch on "Exchange with other clubs" in Settings > Site settings > Functions, then open the federation section of the admin
2. Register partner clubs with their API endpoint URLs
3. Exchange API keys (public key `pk_` and secret key `sk_`). The site shows the secret it
   creates only once: copy it from that page
4. API calls are signed with HMAC-SHA256 for security

### Security

- All API requests are HMAC-SHA256 signed
- Timestamp validation (5-minute window) prevents replay attacks
- Rate limiting: 60 requests/hour per partner
- HTML content is sanitized before storage

---

## 14. Demo Data

### Populating Demo Content

The demo system uses **per-language SQLite fixtures**.  Each fixture
contains a complete standalone site in one language — pages, events,
members, navigation, images, federation data and more.

### Building Fixtures

```bash
# Build one language
bash scripts/dev.sh manage build_demo_db --lang en
bash scripts/dev.sh manage build_demo_db --lang it

# Build all available languages at once
bash scripts/dev.sh manage build_demo_db
```

Fixtures are written to `fixtures/demo/demo_<lang>.sqlite3`.

### Loading Demo Content

```bash
# English-primary site (clean start)
bash scripts/dev.sh manage load_demo --lang en --primary --flush --apply

# Italian-primary site (clean start)
bash scripts/dev.sh manage load_demo --lang it --primary --flush --apply

# Add a second language to an existing site (does NOT overwrite)
bash scripts/dev.sh manage load_demo --lang it --apply
bash scripts/dev.sh manage load_demo --lang en --apply
```

| Flag | Effect |
|------|--------|
| `--lang XX` | Language code. Fixtures available: `en`, `it` |
| `--primary` | Set this language as default, create Site + root page + all shared (non-translatable) snippets |
| `--flush` | Delete the content first: all pages, settings, registrations and more, not only the demo |
| `--apply` | Really do it. Without it the command only lists what it would delete and load |

**Default behaviour (no `--primary`)**: adds pages as a secondary
language.  Non-translatable data (categories, FAQs, testimonials,
press releases, brand assets, photo tags, aid skills, place tags) is
reused from the primary import.  Translatable snippets (products)
are created as linked translations.  Pages are linked to the
primary-language pages via deterministic UUID keys.

### What Gets Created

Each fixture contains:
- 4 News categories, 5 Event categories, 3 Partner categories
- 3 Membership products (Standard / Supporter / Premium)
- 3 Testimonials, 4 FAQs, 6 Aid skills
- Full page hierarchy: Home, About, Board, News (6 articles), Events (6), Gallery, Contact, Privacy, Conditions of sale (an example text), Transparency, Press, Membership Plans, Federation, Partners (3), **Places (5 + 1 Route)**
- Navbar and Footer with menu items and social links
- Complete Site Settings with ColorScheme
- 5 demo members with mutual-aid profiles
- Federation: 3 partner clubs, external events, interests, comments
- Notifications, contributions, comments, reactions
- 21 photos from `apps/core/demo/photos/`, and a "Photo Credits" page, linked in the footer, that names their authors
- 3 albums in the gallery, made of these photos

All slugs and URLs are native to the fixture language
(e.g. `/en/news/` vs `/it/notizie/`).

### Architecture

```
apps/core/demo/
├── schema.py        # SQLite table definitions + deterministic UUIDs
├── data_en.py       # Complete English data dictionary
├── data_it.py       # Complete Italian data dictionary
├── photos/          # The photos and credits.csv: author, licence, source, changes
├── photos.py        # Reads the credits and writes the page that shows them
└── loader.py        # DemoLoader: reads .sqlite3 → populates Django/Wagtail

apps/core/management/commands/
├── build_demo_db.py # data_*.py → fixtures/demo/demo_*.sqlite3
└── load_demo.py     # Orchestrator: calls DemoLoader
```

### Demo Content Sources

Event data is inspired by real motorcycle club events from Northern Italy:
- **Avviamento Motori, Lands of Pisa, Spring Bayern Treffen**: annual rallies
- **Rally Lago di Garda**: lake touring event
- **Club-organized**: Tour delle Orobie, Track Day Franciacorta, Ride for Children

---

## 15. Troubleshooting

### Common Issues

**Site shows "Welcome to Wagtail" instead of demo content:**
```bash
bash scripts/dev.sh manage build_demo_db --lang en
bash scripts/dev.sh manage load_demo --lang en --primary --flush --apply
```

**Database migrations out of sync:**
```bash
bash scripts/dev.sh manage migrate
```

**Static files not loading:**
```bash
bash scripts/dev.sh manage collectstatic --noinput
```

**Page tree corruption:**
```bash
bash scripts/dev.sh manage fixtree
```

**Reset everything:** delete the containers and all data with the last row of
[this table](../INSTALL.md#native-commands), then:
```bash
bash scripts/dev.sh up
bash scripts/dev.sh manage migrate
bash scripts/dev.sh manage createsuperuser
bash scripts/dev.sh manage build_demo_db --lang en
bash scripts/dev.sh manage load_demo --lang en --primary --flush --apply
```

### Checking System Health

```bash
# Django system check
bash scripts/dev.sh manage check

# Check with deployment warnings
bash scripts/dev.sh manage check --deploy

# Follow the log of the site
bash scripts/dev.sh logs
```

These commands are for the development site. For a site in production see [Operations](../docs/operations.md): settings, updates, backups and the steps to run once after an update.

---

## Appendix: Management Commands

| Command | Description |
|---------|-------------|
| `build_demo_db --lang en` | Build English demo SQLite fixture |
| `build_demo_db --lang it` | Build Italian demo SQLite fixture |
| `build_demo_db` | Build all available language fixtures |
| `load_demo --lang en --primary --flush --apply` | Load English demo as primary (clean start) |
| `load_demo --lang it --primary --flush --apply` | Load Italian demo as primary (clean start) |
| `load_demo --lang it --apply` | Add Italian pages to existing site |
| `load_demo --lang en --apply` | Add English pages to existing site |
| `reload_demo` | List what a [reload of a demo site](../docs/operations.md#demo-site) deletes; `--apply` does it, with a backup first unless the site reloads itself |
| `createsuperuser` | Create admin user |
| `migrate` | Apply database migrations |
| `collectstatic` | Collect static files for production |
| `fixtree` | Fix Wagtail page tree inconsistencies |
| `rebuild_references_index` | Rebuild the list of where images and documents are used |
| `update_index` | Rebuild the search index |
| `restrict_translations` | List the translations more public than their original page; `--apply` restricts them |
| `clean_photo_uploads` | List the uploaded photos to move to the private folder or remove, and the images with a GPS position to clean; `--apply` does it |
| `remove_card_files` | List the old membership card images; `--apply` removes them |
| `sync_federation` | Sync events with federated partner clubs; `--cleanup` counts the old ones, `--cleanup --apply` deletes them |
