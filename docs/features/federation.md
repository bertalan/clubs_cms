# Federation

Clubs that run ClubCMS can show each other's events. Federation is off until the club
[switches it on](README.md#functions-that-start-switched-off), and it also needs
`FEDERATION_OUR_CLUB_CODE` and `FEDERATION_OUR_CLUB_NAME` in the environment. While it is
off, the API answers 404 and no synchronisation runs.

## What clubs exchange

- Events that are live and public.
- For each event, how many people are interested, going or maybe going. A number below 3 is
  never sent: the partner reads "fewer than 3".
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

The position of an event goes out and comes in only if it can exist, with both numbers. Any other
one counts as no position: the event is exchanged all the same, and the search near a place does
not find it.

Of the description our site keeps the first 20,000 characters, about 3,000 words, and only
the formatting of a text: no scripts, images or forms.

An answer with the events can be up to 2 MB. A longer one counts as an error: the events
saved before stay as they are, and the partner club in the admin shows the error.

The areas of roadside help are read in the same synchronisation. If a partner does not give
a good answer, its areas leave the site until the next one. A partner with an older version
refuses the request, and nothing else happens.

Each partner can send 60 requests in an hour of the clock. After that the API answers 429.

The worker synchronises every hour with the partners whose key and secret are filled in. Each one
has a job of its own, so one that does not answer takes no time from the others. It is asked again
the next hour, and never has two jobs in the queue. By hand:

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
| Read how many of our members are interested, and the comments | no | only their own comments | yes | yes |
| Declare interest and write comments | no | no | yes | only if active member |
| Delete a comment | no | their own | their own | their own; a superuser any, in the Django admin |
| Approve clubs and events, synchronise | no | no | no | in the admin, with permission |
| Read how many members of the partners are interested in our events | no | no | no | with the permission to change registrations or partner clubs |

In the search, a visitor who has not logged in reads that opening the event needs an
account. Without a federation page on the site, the result leads to the partner's page.

Who cannot answer or comment reads why on the page of the event: the card is missing, expired,
suspended or no longer valid, with a link to what to do. `members_only()` in
`apps/members/access.py` decides and explains, also for who sends the form all the same.

A registration for a partner event takes place on the partner's site.

## The interest of the partners

Reports > Interest of the partner clubs lists the coming events with the numbers that each
partner has sent. Each site counts once a day, at 04:00, and sends those numbers until the next
night: a member who changes their choice changes nothing before then. The reason is in the
[decision](../decisions/federation-no-personal-data.md). Numbers that do not come again are
forgotten after three days.

Each event is one request. A partner gets at most 40 in an hour, the next events first, and the
others follow in the next hours. Each partner has a job of its own, so one that does not answer
takes no time from the others. If it does not answer, or refuses because the requests are too
many, the same numbers go again an hour later. An error about one event does not stop the next
ones. An event with only small numbers gets no
message, unless the partner has earlier numbers to forget.

The public page of an event shows one total to everybody: how many people of the partner clubs are
going, interested or may go. It says "at least", because a club does not send a number below 3.
So the smallest total is 3, and below that the page says nothing. A number above 1000, which no
club has for one event, is not kept. The page names no club. The total is
read at each visit, so it is as fresh as the last message of each partner: normally of the last
night.
