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

The products of a member add a second level. Each `Product` can give the right to vote, to
upload photos, to register for events and to get a discount. A member without any product
has no restriction and no discount. A member with products has a right when at least one of
them gives it.

## Names

To print a member's name, call `ClubUser.get_visible_name(viewer=...)`. It returns:

- for staff, the full name and the display name
- for an active member, the full name if the owner of the profile allows it
- for anyone else, the display name, or the first name and the initial of the last name
