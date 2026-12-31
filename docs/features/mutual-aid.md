# Mutual aid

Members can offer help to riders who break down near them. The section is a page,
`MutualAidPage`, and every part of it requires sign-in. It exists only after the club has
[switched it on](README.md#functions-that-start-switched-off).

## Who can do what

| Action | User | Active member | Staff |
|---|---|---|---|
| See the list of helpers | yes | yes | yes |
| See the map, a helper's contact details and the contact form | no | yes | yes |
| Offer help | yes | yes | yes |
| Manage help requests | no | no | in the admin |

The list shows the helper's visible name, city, radius and, if the helper allows it, notes.

## What a helper shares

`AidPrivacySettings` holds one choice for each contact detail, for the notes and for the
position on the map. All of them are off by default.

- A contact detail appears only when its own choice is on, and only to active members and
  staff.
- A helper has a pin on the map only when the exact position is shared.
- The distance in a search is exact only when the position is shared, and only for active
  members and staff. Otherwise it comes from an area of about 10 km and is marked with ≈:
  the exact position cannot be worked out from repeated searches.
- When nothing is shared, the contact form is the way to reach the helper.

Users say that they offer help, with city, radius and notes, in the "Aid" page of the
members area.

## Rules for developers

- Read contact details through the page's privacy checks. A template or an API response
  receives only what the helper shares.
- A new contact detail needs its own choice, off by default.

Not complete: helpers cannot edit these choices by themselves yet, so an administrator does
it in the Django admin. Mutual aid between federated clubs is not complete either.
