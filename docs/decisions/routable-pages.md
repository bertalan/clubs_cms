# Interactive sections are Wagtail pages

Status: accepted.

## Context

Sections such as the members area, event registration and mutual aid need forms, lists and
actions. As plain Django views they would have fixed addresses, and an editor could not
move, name or translate them.

## Decision

Each section is a Wagtail page that uses `RoutablePageMixin`. Its forms and lists are
sub-routes of the page. Django views remain for files, webhooks and JSON answers.

## Consequences

- Editors decide the title, the place in the tree and the translation of a section.
- Code must never write the address of a section by hand. It asks the page, with
  `reverse_subpage()` in Python or `{% routablepageurl %}` in a template.
- A site without the page has no such section, so code that links to it handles its absence.
- Every sub-route checks access by itself, because Wagtail serves the page to anyone.
