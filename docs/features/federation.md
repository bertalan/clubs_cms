# Federation

Clubs that run ClubCMS can show each other's events. Federation is off until the club
[switches it on](README.md#functions-that-start-switched-off), and it also needs
`FEDERATION_OUR_CLUB_CODE` and `FEDERATION_OUR_CLUB_NAME` in the environment. While it is
off, the API answers 404 and no synchronisation runs.

## What clubs exchange

- Events that are live and public.
- For each event, how many people are interested, going or maybe going.
- The areas where the members of a club can help on the road, and how many they are when they
  are 3 or more. Below 3 the partner reads only that some member is available. The request for
  help is made on the site of their club: see [mutual aid](mutual-aid.md).

Names, email addresses, comments and any other data about a member stay on the member's own
site. This is a [decision](../decisions/federation-no-personal-data.md), and any new API
field must respect it.

## Connecting a club

Each club issues the credentials that the other club uses to read its events, so the two
directions are independent. The federation section of the Wagtail admin has a step-by-step
guide. A partner club works only when it is both approved and active.

The site shows the secret it issues only once, on the page that opens after it creates it.
If the secret gets lost, staff create a new key and secret on the page of the partner club,
and the old ones stop working. The database holds the secrets of both directions
[encrypted](../operations.md#keys-of-outside-services).

| Setting on the partner club | Effect |
|---|---|
| Share our events | The partner can read our events |
| Share where our members help | The partner can read the areas where our members can help. Off by default |
| Automatic import | Its events appear on our site as soon as they arrive. When it is off, staff approve each one |

Staff can approve an imported event, withdraw the approval or hide it. The next
synchronisation updates the details of the event and keeps these decisions, with one
exception. When automatic import is off and the partner changes the name, description,
venue, address, image or link, the event leaves the site and waits for a new approval.
A new date or a cancellation appears at once.

The areas of roadside help are read in the same synchronisation. If a partner does not give
a good answer, its areas leave the site until the next one. A partner with an older version
refuses the request, and nothing else happens.

The worker synchronises every hour with the partners whose key and secret are filled in. By hand:

```bash
python manage.py sync_federation --dry-run
python manage.py sync_federation --club <code>
python manage.py sync_federation --cleanup            # counts the old partner events
python manage.py sync_federation --cleanup --apply    # deletes them
```

`--dry-run` lists the clubs that a synchronisation would contact. `--cleanup` does not
synchronise. The worker deletes partner events older than 90 days every night, without
this command.
`python manage.py help sync_federation` lists every option.

## Who can do what

| Action | Visitor | User | Active member | Staff |
|---|---|---|---|---|
| Read the page that explains the federation | yes | yes | yes | yes |
| Find partner events in the site search, with date, place and description | yes | yes | yes | yes |
| Open a partner event or the list of them | no | yes | yes | yes |
| Declare interest and write comments | no | no | yes | only if active member |
| Delete a comment | no | their own | their own | their own, or any in the admin |
| Approve clubs and events, synchronise | no | no | no | in the admin, with permission |

In the search, a visitor who has not logged in reads that opening the event needs an
account. Without a federation page on the site, the result leads to the partner's page.

A registration for a partner event takes place on the partner's site.

Not complete: the interest totals that partners send are stored and not shown on the pages.
