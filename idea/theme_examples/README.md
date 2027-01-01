# Theme Demo Examples

6 navigable themes with 5 pages each. No mandatory external dependencies.

## View the themes online

GitHub shows only the source of an HTML file, so these links open the pages through [raw.githack.com](https://raw.githack.com/). The first time, it asks for a click on **Open the page**.

| Theme | Home | About | Events | Gallery | Contact |
|-------|------|-------|--------|---------|---------|
| **Velocity** | [Home](https://raw.githack.com/bertalan/clubs_cms/main/idea/theme_examples/velocity/index.html) | [About](https://raw.githack.com/bertalan/clubs_cms/main/idea/theme_examples/velocity/about.html) | [Events](https://raw.githack.com/bertalan/clubs_cms/main/idea/theme_examples/velocity/events.html) | [Gallery](https://raw.githack.com/bertalan/clubs_cms/main/idea/theme_examples/velocity/gallery.html) | [Contact](https://raw.githack.com/bertalan/clubs_cms/main/idea/theme_examples/velocity/contact.html) |
| **Heritage** | [Home](https://raw.githack.com/bertalan/clubs_cms/main/idea/theme_examples/heritage/index.html) | [About](https://raw.githack.com/bertalan/clubs_cms/main/idea/theme_examples/heritage/about.html) | [Events](https://raw.githack.com/bertalan/clubs_cms/main/idea/theme_examples/heritage/events.html) | [Gallery](https://raw.githack.com/bertalan/clubs_cms/main/idea/theme_examples/heritage/gallery.html) | [Contact](https://raw.githack.com/bertalan/clubs_cms/main/idea/theme_examples/heritage/contact.html) |
| **Terra** | [Home](https://raw.githack.com/bertalan/clubs_cms/main/idea/theme_examples/terra/index.html) | [About](https://raw.githack.com/bertalan/clubs_cms/main/idea/theme_examples/terra/about.html) | [Events](https://raw.githack.com/bertalan/clubs_cms/main/idea/theme_examples/terra/events.html) | [Gallery](https://raw.githack.com/bertalan/clubs_cms/main/idea/theme_examples/terra/gallery.html) | [Contact](https://raw.githack.com/bertalan/clubs_cms/main/idea/theme_examples/terra/contact.html) |
| **Zen** | [Home](https://raw.githack.com/bertalan/clubs_cms/main/idea/theme_examples/zen/index.html) | [About](https://raw.githack.com/bertalan/clubs_cms/main/idea/theme_examples/zen/about.html) | [Events](https://raw.githack.com/bertalan/clubs_cms/main/idea/theme_examples/zen/events.html) | [Gallery](https://raw.githack.com/bertalan/clubs_cms/main/idea/theme_examples/zen/gallery.html) | [Contact](https://raw.githack.com/bertalan/clubs_cms/main/idea/theme_examples/zen/contact.html) |
| **Clubs** | [Home](https://raw.githack.com/bertalan/clubs_cms/main/idea/theme_examples/clubs/index.html) | [About](https://raw.githack.com/bertalan/clubs_cms/main/idea/theme_examples/clubs/about.html) | [Events](https://raw.githack.com/bertalan/clubs_cms/main/idea/theme_examples/clubs/events.html) | [Gallery](https://raw.githack.com/bertalan/clubs_cms/main/idea/theme_examples/clubs/gallery.html) | [Contact](https://raw.githack.com/bertalan/clubs_cms/main/idea/theme_examples/clubs/contact.html) |
| **Tricolore** 🇮🇹 | [Home](https://raw.githack.com/bertalan/clubs_cms/main/idea/theme_examples/tricolore/index.html) | [About](https://raw.githack.com/bertalan/clubs_cms/main/idea/theme_examples/tricolore/about.html) | [Events](https://raw.githack.com/bertalan/clubs_cms/main/idea/theme_examples/tricolore/events.html) | [Gallery](https://raw.githack.com/bertalan/clubs_cms/main/idea/theme_examples/tricolore/gallery.html) | [Contact](https://raw.githack.com/bertalan/clubs_cms/main/idea/theme_examples/tricolore/contact.html) |

---

## Structure

```
theme_examples/
├── velocity/    # Tailwind CSS - Modern/Dynamic
├── heritage/    # Bootstrap 5 - Classic/Elegant  
├── terra/       # Pure CSS - Eco-friendly with "Biker Boost"
├── zen/         # Pure CSS - Comic/Manga Style
├── clubs/       # Tailwind CSS - Premium Motorsport
└── tricolore/   # Pure CSS - Tribute to Italy 🇮🇹
```

## Pages per Theme

| Page | Description |
|------|-------------|
| `index.html` | Home with hero, stats, events |
| `about.html` | About us, values, team |
| `events.html` | Events/itineraries list |
| `gallery.html` | Images/symbols gallery |
| `contact.html` | Contact form + info |

## Features per Theme

### Velocity
- **Stack**: Tailwind CDN + Google Fonts (Inter, Open Sans)
- **Brand**: "ClubHub"
- **Palette**: Amber/Slate
- **Style**: Rounded cards, blur navbar, pill buttons

### Heritage
- **Stack**: Bootstrap 5 + Google Fonts (Playfair Display, Lato)
- **Brand**: "The Society"
- **Palette**: Navy (#1a2744) / Gold (#D4A520)
- **Style**: Gold borders, dark footer, elegant badges

### Terra
- **Stack**: Pure CSS + Google Fonts (Montserrat)
- **Brand**: "GreenOrg"
- **Palette**: Forest (#2D5016) / Earth (#6B3410) / Accent (#E85D04 "sunset road")
- **Style**: Diagonal hero clip-path, racing stripe cards, hover micro-animations

### Zen
- **Stack**: Pure CSS + System fonts
- **Brand**: "Mindful"
- **Palette**: Ink (#0A0A0A) / Paper (#FFFFFF) + Pop colors (Magenta, Yellow, Blue, Green)
- **Style**: Comic/Manga panels, halftone patterns, speed lines, speech bubbles, color pop

### Clubs
- **Stack**: Tailwind CDN + System fonts
- **Brand**: "EagleRiders"
- **Palette**: Black (#0A0A0A) / Red (#C41E3A)
- **Style**: Full-height hero, uppercase headings, border cards, Italian motorsport aesthetic

### Tricolore 🇮🇹
- **Stack**: Pure CSS + Google Fonts (Montserrat)
- **Brand**: "MotoItalia"
- **Palette**: Green (#009246) / White (#F4F5F0) / Red (#CE2B37) / Gold (#C9A227)
- **Style**: Tricolore ribbons, decorative cockades, gradient badges, hover translateX
- **Target**: Motorcycle tourists in love with Italy
- **Content**: Iconic itineraries (Stelvio, Amalfi, Chianti, Etna, Motor Valley)

## Local Testing

```bash
cd idea/theme_examples/velocity
python -m http.server 8000
# Open http://localhost:8000
```

## Wagtail Integration Notes

These HTML files are static prototypes. In Wagtail:
- Navbar → `NavigationSettings` snippet
- Hero → `HeroBlock` with `get_template()`
- Cards → `CardBlock` with theme template
- Footer → `FooterSettings` snippet

See [docs/themes.md](../../docs/themes.md) for how the themes work.
