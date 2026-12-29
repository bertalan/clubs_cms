# Accessibility at every release

Status: accepted, not implemented yet. The checks start with the
[theme foundation](../BACKLOG.md).

## Context

A club site is for all its members. Six themes with a light and a dark version are too many
to check by eye.

## Decision

Every release meets WCAG 2.2, levels A and AA. WCAG 3 is a draft: the project follows its
progress and does not apply it.

| What | Contrast | Force |
|---|---|---|
| Text | 4.5:1 | Required |
| Large text and focus indicator | 3:1 | Required |
| Long text | 7:1 | Target, when the colours of the theme allow it |

## Consequences

- Each release runs axe on a set of sample pages, followed by a manual test with the keyboard
  and a screen reader.
- A theme below 7:1 on long text gets a warning. Below the required values it does not pass.
- The automatic check covers only part of the criteria, so the manual test is mandatory.
