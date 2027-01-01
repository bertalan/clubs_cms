# The federation exchanges no personal data

Status: accepted.

## Context

Clubs want to see each other's events and know how many riders are interested. Each club
answers for the data of its own members, who gave it to that club alone.

## Decision

The API carries public events and totals. Names, contact details, comments and choices of a
single member never leave the site where the member has an account.

## Consequences

- Interest in an event travels as three numbers: interested, going, maybe. The public page of
  the event shows only their sum, of all the partners together.
- Roadside help travels as areas and numbers.
- A number below 3 never leaves the site: with one member in an area, or one who goes to an
  event, everybody there knows who it is.
- The numbers change once a day, at a fixed time. Two answers close in time would tell a small
  number by difference, and the moment when one member changes their mind.
- The first interested members send nothing: a message without numbers leaves only if the
  partner has earlier ones to forget.
- Comments on a partner's event stay on the site where they are written.
- To register for a partner's event, a member uses the partner's site.
- A new API field needs a check against this record before it is added.

What a partner can still see:

- The difference between two days. If 3 going and 3 interested become 4 going, the partner can
  guess that one of the 3 changed their choice and that 2 are left. It reads neither who nor when.
- That a number was 3 or more and is not any more.
- That a number of 3 or more goes up or down by one from a day to the next.

How it works for clubs and members is in [federation](../features/federation.md).
