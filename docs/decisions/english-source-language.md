# English is the source language

Status: accepted.

## Context

The site has five languages, and gettext needs one language for the strings in the code. The
people who read the code may not share the language of the club.

## Decision

Strings, names and comments in the code are written in English. Italian, German, French and
Spanish are translations. The language of a club's pages is a separate choice, made
in the admin.

## Consequences

- A new string is written in English and marked for translation. The English catalogue can
  stay empty.
- A string without a translation appears in English.
- Some older comments are still in Italian. Translate them when you change that code.
- A change to an English string makes its four translations out of date.

The procedure is in [languages and SEO](../i18n-seo.md#interface-text).
