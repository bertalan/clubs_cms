# Membership

An account and a membership are two separate things. Anyone can create an account and must
confirm the email address. The account becomes a membership when staff approve a request or
issue a card.

## From request to card

1. The user chooses a product on the membership plans page and sends a request. The site
   takes no online payment for memberships.
2. Staff approve or reject the request in the Wagtail admin. This needs the permission to
   change membership requests.
3. An approval adds the product to the user and extends the expiry date by the validity of
   the product. If the membership is still valid, the new period starts from the current
   expiry date. A user without a card number gets one.

A request is pending, approved, rejected or cancelled. Users see only their own requests
and can cancel the pending ones.

Staff can also issue, renew, suspend, reactivate or terminate a card from the user's page
in the admin, with the permission to change users. A suspended or terminated card makes the
member inactive, whatever the expiry date says.

## The card

- Only the owner can open the card page and download the PDF, QR code or barcode.
- The QR code holds the name, the club, the card number and the expiry date. It never holds
  the email address, phone, tax code, home address or date of birth.
- The site builds these files in memory at each request.

Partners check a card with the [verification page](partners.md#checking-a-membership).

## What other people see

Three choices in the member's privacy settings, all off by default:

| Choice | Effect when on |
|---|---|
| Member directory | Active members and staff find the member in the directory: visible name, photo, city, member since. A member whose card is expired or suspended is not listed until the renewal |
| Public profile | Anyone can open the profile page: visible name, city and province, bio, member since, active membership |
| Real name | Active members see the full name in place of the display name |

Email address, phone, tax code and home address appear in none of these pages.

Someone who is signed in without an active membership reads why the directory is closed. The
rule is `ClubUser.can_see_directory`.

## Rules for developers

- Test the right you need, such as `user.can_upload`, and `user.is_active_member`. Do not
  read the products directly.
- Any new page about members uses `get_visible_name()` and respects the three choices.
- A new personal field stays out of the QR code, the directory and the public profile.

Not complete: a product can give the right to vote, and the card shows it. The site has no
online voting.
