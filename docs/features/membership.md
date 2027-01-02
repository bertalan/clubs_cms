# Membership

An account and a membership are two separate things. Anyone can create an account and must
confirm the email address. The account becomes a membership when staff approve a request or
issue a card.

Who signs up ticks "I am at least 18 years old". Without the tick there is no account. The
site saves the day in `adult_declared_on`, and the member's page in the admin shows it. The
members who were there before, and those added by staff, have no declaration: the admin says
so and nothing is closed to them. The site has no date of birth and computes no age.

The box is in `apps/members/signup.py`. allauth builds every sign-up form on it, so it also
holds for a social account, if a club adds one.

## From request to card

1. The user chooses a product on the membership plans page and sends a request. The site
   takes no online payment for memberships. Staff cannot write a request for somebody: to give
   a card without one they have "Issue Card" on the page of the member.
2. Staff approve or reject the request in the Wagtail admin. This needs the permission to
   change membership requests.
3. An approval adds the product to the user and extends the expiry date by the validity of
   the product. If the membership is still valid, the new period starts from the current
   expiry date. A user without a card number gets one.

The validity is a number of days. 365 days count as one year, 730 as two, and so on, and end on
the same day of the year: a yearly membership that expires on 31 December always does. One that
expires on 29 February goes on to 28 February. Any other number, 366 included, counts days. The
date comes from one function, `new_expiry()` in `apps/members/utils.py`.

A member can ask again for a product that they have from 30 days before the expiry date, the day
of the first reminder. The number is `RENEWAL_DAYS` in `apps/members/models.py`. Before that day
the pages say from when the renewal opens, and have no button. After the expiry date, or once
staff terminated the card, the member can ask for any product. Who has no expiry date cannot
ask again for the product that they have.

A member has one pending request at a time for a product, in any language. The reminder of who
has already asked says that the club has the request. The buttons and the answer of the site come
from the same method, `ClubUser.with_request_state()`.

The expiry date is one for the whole membership, not one for each product. Who has two products
and renews one keeps both until the new date. If staff approve two requests, the periods of both
are added.

If the card was terminated, the approval gives a new one: another number, "member since" that
day, and the validity counted from that day. The days left of the closed membership are lost.
A suspended card stays suspended until staff reactivate it.

A request is pending, approved, rejected or cancelled. Users see only their own requests
and can cancel the pending ones.

Staff can also issue, renew, suspend, reactivate or terminate a card from the user's page
in the admin, with the permission to change users. While the user has a pending request, that
page has a link to it in place of the buttons to renew and to issue: the approval adds its own
period, and the two together would count twice. Renewing and issuing also do nothing when the
card number or the expiry date is no longer the one on the page: a double click adds one
period. A suspended or terminated card makes the member inactive, whatever the expiry date
says.

Several people can change the same member at once. The page of a member in the admin saves only
what that person changed on it, so a page that stayed open does not undo a renewal or a choice
that the member made in the meantime. The buttons of the card lock the row first.

## When somebody leaves the club

The site deletes the account and the data of who is no longer a member after 12 months. The
number of months is in the site settings, under General. The day from which they count:

| Who | From when |
|---|---|
| Former member | The expiry date of the membership |
| Former member whose card staff terminated before the expiry date | The day staff did it. It no longer counts after a new card or a new request that staff approved. Suspending a card changes nothing |
| Account that never became a member | The last login, or the registration if there was none |

Nobody can undo it, so at least 30 days before the home page of the admin says who and when, and
the site writes to the person: the day, how to stay, how to get a copy of the data. It is one
email, in the language of the person. This also holds if the term passed long ago or the club just
lowered the number.

- The 30 days start with the email. If the mail server refuses it, the site tries again every day
  and the day of the deletion moves on. The panel says "no email sent" next to the name.
- A former member reads where to ask for a plan. Who cannot come back that way, because the
  card is suspended, the account is off or the club has no plan on the site, reads only to
  write to the club.
- Who receives the newsletter reads that it goes on, with the link that stops it.
- Without an email address, and on a demo site, the 30 days start with the notice in the admin.
- If the worker was off for more than two days, or the site comes back from an older copy, the
  days off do not count.
- A renewal stops it, and so does a login for who never became a member. Who leaves again later
  gets a new email.

The email has a link to the page where the person downloads their data, if the account can still
log in. Otherwise it says to ask the club, and a reply goes to the email address in the site
settings, under Contact.

These people are never deleted:

- staff, superusers and whoever can enter the admin through a group;
- the owner of a partner page;
- whoever has a registration for an event that is not over, also as a passenger;
- whoever has a membership request that staff have not answered;
- a member added by staff with a card, a product or a "member since" date but no expiry date,
  until staff terminate the card: nothing says when that membership ended.

What stays and what goes:

| Data | What happens |
|---|---|
| Registrations with a price or a payment | They stay with the amounts and the payment IDs, without names, notes and contacts. In [the book of the money](events.md#the-book-of-the-money) the card number stays too |
| Approved membership requests | They stay with product and dates, without the person and the notes |
| Other registrations and requests, comments and the replies to them, contributions, uploads, requests for help, notifications, devices | Deleted |
| Profile photo, and the other photos that the member sent | Deleted, unless the site uses them elsewhere or staff put them in a collection |
| Published articles and approved photos | They stay on the site, without the author |
| Newsletter subscription | It stays: it is a choice of its own, and each email has a link to unsubscribe |
| History in the two admins | The entries about the account are deleted. The ones about its comments, requests and the like stay without their title, which names the person. A new entry says who deleted the account and when, with its number and no name. It has no author if the site did it at night |
| What the person did as staff | The entries of Reports, Site history stay, also the one of an export of the members |
| Backups | A copy made before keeps the data until it is deleted |

## A member asks for the deletion

The page "Your data", linked from the profile, has the button "Ask the club to delete my
account". The site asks for the password first, and stores the request (`DeletionRequest`). Whoever
can delete members gets a task by email, and the home page of the admin lists the requests. Until
somebody confirms, nothing changes and the member can take the request back from the profile.

The member gets an email at once, whatever the settings of the notifications say. It tells what
happens next, how to keep the account, and what to do if somebody else made the request: take it
back from the profile and change the password. It has no personal data apart from the visible
name. If it cannot leave, the log says so without the address, and the request stays.

The page where staff confirm says what happens to this member. Then the account goes in the same
way as the one of a former member, see the table above, with these differences
(`apps/members/deletion.py`):

- The registrations for the events to come are cancelled first, so the places go to the waiting
  list. Nobody gets the message about a cancelled registration: the member knows.
- If the member has paid for an event that is not over, the site does not delete: afterwards nobody
  would know whose money it was. Staff decide about the refund, cancel the registration and come
  back. A bank transfer that has not arrived yet and a late payment without a decision do not stop
  the deletion, but the page says that they exist. If staff had set a payment to pending and the
  club has the money, the account goes, and staff decide about it in the list of the payments.
- The open requests for help, sent and received, are deleted. The page says so, because only staff
  can tell the people who wait.
- What has only an email address goes too: the newsletter subscription, the contact messages, the
  registrations and the requests for help sent without logging in. It counts for every address
  that the member has confirmed, also an earlier one.
- Where somebody else wrote the member as the passenger, the registration stays without the name
  and the contacts of the passenger. The page says so, because only staff can tell who made it.
- The member gets one last email. If it does not leave, the page says so.

Staff, superusers and whoever can enter the admin cannot ask, and a request does not count any more
if the person gets such a role afterwards. The owner of a partner page can: the page stays, without
an owner and without the address that staff wrote for them.

## Accounts of the staff

Members and staff are rows of the same table. An account is of the staff if it is a superuser,
has the staff status, or has the permission to enter the admin, also through a group and also
while the account is not active. Only a superuser changes one: data, email, password, state,
roles and card. Who has the permission to change members still changes all the others, and
everybody changes their own data under Account.

Only a superuser gives a role. Under Settings, Users the others do not see the administrator box
and the groups, and the site ignores them if they arrive.

Only a superuser makes, changes or deletes a group, because all its people get what the group may
do. Whoever has the permission about groups still reads the list under Settings, Groups, and a
page that they cannot use says who can.

[`staff_accounts.py`](../../clubcms/apps/members/staff_accounts.py) decides. A new page that
writes the account of somebody else has to ask `why_not`, and shows its answer. One that writes a
group has to ask `refuse_group`.

## Staff delete an account

Staff can also delete an account that did not ask, one from the list of members or some together
under Settings, Users. The same data goes and the same data stays, and a paid registration for an
event to come stops it too. The page that asks for the confirmation says the same things as the
one of a request, for each account, and the answer repeats what is left open: a bank transfer that
is expected, with its reference, a payment that waits for a decision, a request for help. If one of
several accounts has to stay, or an error stops it, the others go: the answer names who was deleted
and who was not. Nobody writes to the person, unless they had asked for the deletion.
Staff do not delete themselves, and only a superuser deletes an [account of the staff](#accounts-of-the-staff).

## A member downloads their data

The profile has the button "Download my data". The site asks for the password again, and gives a
ZIP file with a page to read (`data.html`), the same data for a program (`data.json`) and the
photos that the member uploaded. Nobody but the member can ask for it: there is no such button in
the admin. At most five files an hour, and neither the browser nor a proxy keeps a copy.

`apps/members/export.py` says what goes in the file. A test reads the models and fails when a new
one points at the account, or when a table in the file gets a new field, until somebody decides
there. What stays out:

- the password, the keys of the second step and of the devices, the tokens in the links;
- who the other people are: the member who helped, the staff who decided, the partner who checked
  the card. The passengers and guests that the member wrote down are in the file;
- the notes that only staff read, such as the reason of a suspended card;
- what the person did as staff: the rows are about other people or about the pages of the club.

Some rows have only an email address: newsletter, contact messages, registrations and requests
for help sent without logging in. They are in the file if the member has confirmed that address,
also when it is not the main one any more.

## The list of the members in a file

The list of the members in the admin has "Export the list", for who has the permission "Can
export the list of members" besides the one to see the list. Nobody has it at the start except
the superusers: give it to a group in the settings of the admin, under Groups.

The file is a spreadsheet (`.xlsx`) with the members of the list, with the same filters, search
and order. It holds the card, the name, the contacts, the address and the plans; the columns are
in `COLUMNS` in `apps/members/views_list.py`. The notes, the choices of the member, the photo
and the reason of a suspension stay out. What a member wrote never runs as a formula.

Reports > Site history says who made a file, when, and with how many people.

## A member changes the email address

The page `/en/account/email/` adds an address, confirms it with an email, chooses the main one
and removes the others. Every change asks for the password again, if it was not given in the
last five minutes. Staff change their own address there too: the account page of the admin
has only the name.

## A new password

The members ask for a link at `/en/account/password/reset/`, and who works in the admin also at
`/admin/password_reset/`. The page answers the same thing for every address, and the request does
not look for the account: the worker does (`apps/members/password_reset.py`). So neither the
answer nor its time tells who has an account. An address without an account gets no email: a
stranger could make the site write to anybody. Without a running worker no link leaves.

There are two limits for an address, and they hold for both pages together:

- Five requests a minute, whether there is an account or not. Then the page says that there were
  too many. This is the limit `reset_password` of django-allauth.
- Five emails in 24 hours (`EMAILS_A_DAY`). The page does not change its answer, and the worker
  writes in the log the number of the account, without the address. The count is in the shared
  cache.

Somebody who knows an address can use up its five emails, but cannot keep the owner out. The
emails go to the owner, and the link of each one works for three days. An email that did not
leave does not count. A login, a new password or a new address end the links sent before, and
start a new count. In the worst case the owner has deleted all the emails of the day, and waits
for the next one until 24 hours after the first.

## The card

- Only the owner can open the card page and download the PDF, QR code or barcode.
- The QR code holds the name, the club, the card number and the expiry date. It never holds
  the email address, phone or home address.
- The site builds these files in memory at each request.

The PDF has the size of a credit card, front and back. The card page says everything that
the PDF says.

| Side | What it says, in this order |
|---|---|
| Front | The member's name, the validity, the club, the card number, the join date. The logo of the club if it can be read on white |
| Back | The QR code and the barcode, each with a label, then the address, phone and email address of the club |

A card in order shows "Valid until" and the date. Any other card shows a word first:

| Word | When |
|---|---|
| Suspended, Terminated | Staff changed the status of the card. The reason is never on the card |
| Expired | The expiry date is over |
| Not valid | The member has no expiry date |

The band has the main colour of the theme, or of the colour scheme of the club. Its text is
black or white, whichever reads better.

The PDF has tags, a language, a title and alternatives for the pictures, so a screen reader
can read it. In December 2026 the validator veraPDF found no error against PDF/UA-1. Names in
Latin, Greek and Cyrillic letters are printed as they are. Names in other scripts are written
in Latin letters. The logo is a PNG, a JPEG, a WebP, an AVIF or a GIF: the admin takes no SVG.

Partners check a card with the [verification page](partners.md#checking-a-membership).

## What other people see

Three choices in the member's privacy settings, all off by default:

| Choice | Effect when on |
|---|---|
| Member directory | Active members and staff find the member in the directory: visible name, photo, city, member since. A member whose card is expired or suspended is not listed until the renewal |
| Public profile | Anyone can open the profile page: visible name, the photo that the member added, city and province, bio, member since, active membership |
| Real name | Active members see the full name in place of the display name |

Email address, phone and home address appear in none of these pages.

The member adds, changes and removes the profile photo in the profile. Only an active member adds
one, because it is online at once and nobody checks it before. The photo follows the choice of each
place: the two above, and "Show profile photo" for the [helper page](mutual-aid.md). A photo that
staff chose is not on the public profile, which shows the initials instead. The photo has the
limits and the cleaning of the other photos that members send. When the member or the staff change
it, the photo that the member had added is deleted with its file, unless the site shows it
elsewhere or staff put it in a collection. A photo that staff chose from the library stays there.
The code is in `apps/members/portraits.py`.

The site does not ask for a tax code, an identity document, or the date and place of birth. For the
passenger of an event it asks the name, a phone number, an email address and an emergency
contact, and for the extra guests their names. It [deletes them 12 months after the
event](events.md#after-the-event). Do not add a field for health data: the notes of a
registration say to write only that there is a food intolerance, and to tell the details in
person.

Someone who is signed in without an active membership reads why the directory is closed. The
rule is `ClubUser.can_see_directory`.

## Rules for developers

- Test the right you need, such as `user.can_upload`, and `user.is_active_member`. Do not
  read the products directly.
- Any new page about members uses `get_visible_name()` and respects the three choices.
- A new personal field stays out of the QR code, the directory and the public profile.
- A form of one person uses `SaveOwnFieldsMixin`, which writes only the columns of the form. A
  view that reads a row, decides and writes takes it with `select_for_update()`.
- The PDF of the card is in `apps/members/card/`. Write every text with `fit()`, which
  measures it, and draw inside `tag()` or `decoration()`. The tests fail when two texts
  overlap, a text is smaller than 6 points or a drawing has no tag.
- What you add to the PDF goes on the card page too.
