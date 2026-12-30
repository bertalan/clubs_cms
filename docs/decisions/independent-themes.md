# Themes are independent packages

Status: accepted, the first part is done. Each theme has a manifest: see
[themes](../themes.md). The pages still use the
[three CSS levels](../architecture.md#styles).

## Context

Today the six themes share one stylesheet and appear in a fixed list in the code. A change to
the look of the site often means the same edit in six files, and a club cannot remove a theme
or add its own without changing the project.

## Decision

A theme becomes a folder with a manifest that describes it: name, colours, fonts and other
values. The structure of the pages stays in one stylesheet that every theme uses. A club can
create, turn off or remove a theme without touching the others.

## Consequences

- The folders hold the files. The database says which themes exist and which are on.
- The settings of the site must work when the chosen theme is no longer there.
- The guide for theme authors is part of the project and describes the manifest.
- The six current themes move to the new form one at a time. The two systems live together
  until the last one has moved.
