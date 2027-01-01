# Partners

A partner is a business or a club that offers something to the members. `PartnerIndexPage`
lists the partners and each one has a `PartnerPage`. The pages are public.

## Partnership

Each partner page has the dates of the partnership and a partner owner, `partner_owner`,
who is a user of the site. Staff choose the owner in the admin. The Wagtail page owner is
someone else: usually the person who created the page.

A partner with an end date leaves the list and the home page the day after it. Its page
still opens, and the site search still finds it: to remove both, unpublish the page.

## Checking a membership

A partner can check a card at the counter, at `/<language>/partners/verify-member/`.

| Who | Can use the check |
|---|---|
| Staff | always |
| Partner owner | while the page is live and the partnership is valid today |
| Anyone else | no |

The check needs the card number and a second detail given by the member: the name, the city
or the phone number. The name can be the full one, as the card shows it, or the display name.
For a valid membership the answer contains two things: the member's display name and the expiry date. It
never contains other data. The site records every check, with the card number and the result,
and deletes the record after 90 days.

## Duties

- Remove the partner owner, or end the partnership, when the agreement ends.
- Developers do not add fields to the answer. The two above are the limit.
