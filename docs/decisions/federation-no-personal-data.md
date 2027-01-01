# The federation exchanges no personal data

Status: accepted.

## Context

Clubs want to see each other's events and know how many riders are interested. Each club
answers for the data of its own members, who gave it to that club alone.

## Decision

The API carries public events and totals. Names, contact details, comments and choices of a
single member never leave the site where the member has an account.

## Consequences

- Interest in an event travels as three numbers: interested, going, maybe.
- Roadside help travels as areas and numbers.
- A number below 3 never leaves the site: with one member in an area, or one who goes to an
  event, everybody there knows who it is.
- Comments on a partner's event stay on the site where they are written.
- To register for a partner's event, a member uses the partner's site.
- A new API field needs a check against this record before it is added.

How it works for clubs and members is in [federation](../features/federation.md).
