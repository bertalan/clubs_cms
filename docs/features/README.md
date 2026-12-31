# Features

One page per area. Each page states what the area guarantees, who can do what, and the
duties of the club staff. How the code does it is in the code.

| Area | Page |
|---|---|
| Accounts, membership requests, membership card, directory | [Membership](membership.md) |
| Registrations, prices, payments, calendars | [Events](events.md) |
| Events and interest shared with partner clubs | [Federation](federation.md) |
| Members who offer help to other riders | [Mutual aid](mutual-aid.md) |
| Notifications and newsletter | [Notifications](notifications.md) |
| Partner pages and membership check at a partner's desk | [Partners](partners.md) |
| Stories, proposals and photos sent by members | [Contributions](contributions.md) |

## Functions that start switched off

On a new site four functions are off, and the club switches on the ones it wants. Beside
each switch a line reminds the club to ask its own adviser first.

| Function | Switch |
|---|---|
| Newsletter | Settings > Site settings, tab Functions |
| Roadside assistance ([mutual aid](mutual-aid.md)) | Settings > Site settings, tab Functions |
| Exchange with other clubs ([federation](federation.md)) | Settings > Site settings, tab Functions |
| Online payments ([Stripe and PayPal](events.md#payments)) | Settings > Payment settings |

While a function is off:

- Its pages, forms and addresses answer 404. Menus, footer, search, sitemap and the buttons
  that lead to a chosen page have no link to them, and the forms of the members do not ask
  about it. A link that an editor wrote inside a text, or an address typed by hand in a
  button, stays there.
- Its jobs send nothing, and the admin menu hides its section. Editors can still prepare its
  page and see the preview.
- What it has saved stays, and works again when the club switches it on. Only the jobs that
  delete old help requests and old partner events go on. To delete the rest, do it in the
  admin before switching the function off.
- Who is subscribed to the newsletter can always leave it, but nobody can confirm an address.
  So the days to confirm do not pass: the job that deletes the addresses waits, and moves the
  dates when the newsletter is on again.
- The site still records an online payment that a member had already started.
- A partner club that asks where our members help on the road gets an error while roadside
  assistance or the exchange is off, and the areas of the partners leave our site.

The update that brought these switches left on what a site was using: the newsletter if it
had subscribers, newsletters or a published page, roadside assistance if it had requests,
members who offer help or a published page, the exchange if `FEDERATION_ENABLED` was true in
the environment and there were partner clubs. If the exchange stayed off and its page was
published, `migrate` prints that the page is now hidden. Nothing changes for Stripe and
PayPal. The demo data switch the first three on, and Stripe or PayPal in test mode if their
test keys are saved.

In the code, [`functions.py`](../../clubcms/apps/website/functions.py) says whether a
function is on. Anything new that belongs to one of them must ask it.

## Roles

| Role | How the code recognises it |
|---|---|
| Visitor | Not signed in |
| User | Signed in |
| Active member | `ClubUser.is_active_member`: the expiry date has not passed and the card is active |
| Partner owner | The user chosen as `partner_owner` on a `PartnerPage` |
| Staff | `is_staff` is on |
| Admin user | Can enter the Wagtail admin. Groups and permissions decide what they can edit |

"Staff" and "admin user" are separate. A new editor may need both: the `is_staff` flag for
the staff pages on the site, and a Wagtail group for the admin.

The products of a member add a second level. Each `Product` can give the right to upload
photos, to register for events and to get a discount. A member without any product has no
restriction and no discount. A member with products has a right when at least one of them
gives it.

## Names

To print a member's name, call `ClubUser.get_visible_name(viewer=...)`. It returns:

- for staff, the full name and the display name
- for an active member, the full name if the owner of the profile allows it
- for anyone else, the display name, or the first name and the initial of the last name
