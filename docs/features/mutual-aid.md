# Mutual aid

Members can offer help to riders who break down near them. The section is a page,
`MutualAidPage`. It exists only after the club has
[switched it on](README.md#functions-that-start-switched-off). Only members with a valid
membership and staff see who can help. The form at `ask/`, below the address of the page, is
open to everybody.

## Who can do what

| Action | Visitor | User | Active member | Staff |
|---|---|---|---|---|
| Ask for help in an area, without knowing who can help | yes | yes | yes | yes |
| See the list and the map of the helpers, their contact details and the contact form | no | no | yes | yes |
| Offer help | no | saved, not listed | yes | yes |
| Manage help requests | no | no | no | in the admin |

A user is who has an account and no valid membership. Everybody can open an account, so a
user sees what a visitor sees: the list and the page of a helper lead to the open form, and
the contact form and the JSON of the map answer 403. Above the form the user reads why the map
is not there and what to do, such as renewing: `why_no_helpers()` in `apps/members/access.py`.

The list shows the helper's visible name, city, radius and, if the helper allows it, notes.
Without a town a helper is neither in the list nor on the map, so the "Aid" page and the page of
the member in the admin ask for it before they save the offer.

A helper is a member with a valid membership, or staff. Who leaves the club, or lets the
membership expire, disappears from the list and from the map at once, from the numbers the
day after, and comes back with a valid membership. The rule is only in `helpers_today()`,
in `apps/mutual_aid/areas.py`.

## What a helper shares

`AidPrivacySettings` holds one choice for each contact detail, for the notes and for the
position on the map. All of them are off by default. The helper changes them in the "Aid" page
of the members area, together with the availability. The page says when a choice has no
effect because the profile does not have that detail. Nobody else can change them: a
superuser can read or delete them, in the Django admin.

- A contact detail appears only when its own choice is on, and only to active members and
  staff.
- The WhatsApp button needs the mobile number to be shown too, and written with the country
  prefix.
- Who stops helping, or is no longer a member, keeps the choices, but nobody can see
  anything.
- On the map a helper is one of three things, and the page counts them:

  | The helper | On the map | On the card |
  |---|---|---|
  | shares the exact position | a pin at the exact point | On the map |
  | gave a position and does not share it | a circle of 8 km around the centre of an area | Area on the map |
  | wrote only the town | nothing: the helper is in the list | Only the town |

- The areas are squares of 0.1 degrees, the same for everybody: two helpers in different
  points of one square give identical data. The server rounds, so the exact position never
  reaches the browser of the others, and the popup says that the circle is not the exact
  place. One circle stands for all the helpers of its area.
- The distance in a search is exact only when the position is shared. Otherwise it starts
  from the centre of the same area and is marked with ≈: the exact position cannot be worked
  out from repeated searches.
- When there is nobody to draw, a sentence takes the place of the map. A search near a place
  keeps the map.
- The "Aid" page tells the helpers what the others see now, next to their own map.
- When nothing is shared, the contact form is the way to reach the helper.

These choices concern the members of the same club. Visitors and partner clubs never see
any of it.

Users say that they offer help, with city, radius and notes, in the "Aid" page of the
members area. Who offers help has to write the city: the list and the map leave out a helper
without one, and the page tells it to who was saved without. While roadside assistance is off, that page answers only who saved something
there: it shows what is saved and has a button that deletes it, together with the choices
about the contacts.

## The form open to everybody

The form at `ask/` needs no account. The person chooses an area and writes the request, with
a phone number or an email address.

- Only the members who said yes to requests from people who are not members get them. The
  answer is off for everybody until the member gives it, in the "Aid" page of the members
  area or on the help page. The others go on helping the members, who find them in the list.
  The site keeps the day of the yes (`ClubUser.aid_open_since`); the staff can read it and
  cannot give it.
- Who offered help before the site had this question gets
  [one email](#the-question-to-who-already-offered-help) about it.
- Every member who said yes and offers help in that area gets an email of their own, with
  everything the person wrote. The member decides whether to answer. Who replies shows their
  own address: the email says so. The headers of the email ask the mail programs not to send a holiday
  reply, which would show the address of the member.
- Only members with a valid membership, and staff, get the email and count as available. An
  account alone is not enough, because everybody can open one.
- The page never shows who can help, and the email never goes back to the visitor.
- The page says that the request was received, and the worker sends the emails. If the page
  sent them, the time of its answer would tell how many members are in the area. The queue
  keeps only the number of the request.
- The staff see in the list of the requests how the emails went: Pending, Sent, Sent only to
  some members, or Failed. After Failed nobody tries again: the staff call who asked. Pending
  for more than a few minutes means that the worker is not running.
- The request does not pass through the notifications. A member who turned off "Mutual aid
  requests" there does not receive it, and does not count as available.
- The spam checks are the ones of the contact page, and so is the limit of five requests an
  hour for each address.
- An area receives at most ten requests an hour from everybody together, so that nobody can
  fill the mailbox of a member. The numbers are in `RATE_LIMITS`, in
  `apps/website/services_contact.py`.
- The staff find the requests in the admin, under Mutual Aid. A daily job deletes every help
  request after 90 days, also the ones between members.

Who opens the help page without a valid membership arrives at this form. A visitor without a
login also finds there the link to log in for the members. So a menu item that opens the
help page is enough for everybody.

### The question to who already offered help

The members who offered help before the update that brought the question have not seen it. The
site writes to each of them once, in their language, with the link to the help page. The link
changes nothing: the answer is a button on the page, after the login. No answer means no.

- The update marks them (`ClubUser.aid_question_due`). Who starts to offer help later finds
  the question on the page and gets no email.
- The email goes only to members with a valid membership and to staff, at a verified address,
  and not to who turned off the emails or the "Mutual aid requests" of the notifications. Who
  renews the membership later gets it then.
- It leaves only while roadside assistance is on and the help page is published, and never
  from a demo site.
- A [daily job](../operations.md#background-worker) sends 20 emails at a time, and the next
  group is a new job. The mark goes away before the email leaves, so nobody gets two: if the
  mail server refuses an email, or the worker stops at that moment, that person gets none and
  still finds the question on the page. After an error the others wait until the next day.
- The staff read the day of the email in the page of the member, under the help offered. No
  other switch is needed: with nobody left to ask, the job does nothing.

## What a partner club knows

A partner reads in which areas our members can help, only after staff turn on "Share where
our members help" on the page of that partner. It never receives a person. See
[federation](federation.md).

`apps/mutual_aid/areas.py` makes the only public answer. It is coarse on purpose, because a
member who is alone in an area can be recognised:

- It counts only the members who said yes to requests from people who are not members.
- The number is there from 3 members up. Below, the answer says only that some member is
  available, the same for one and for two.
- An area is a square of a fixed grid, half a degree on each side: about 55 by 39 km in
  Italy. Who asks cannot choose the place or the size.
- Its name is the town that most of its members wrote, if at least 3 wrote it. A member
  writes the town by hand, and the word of one person must not leave the site. All the
  members of the areas without a name are together in "other areas".
- Members without a position join the area of the others in the same town.
- The list changes once a day, so two answers of the same day do not show that one member
  came or left. The request itself goes to who is available at that moment in the places that
  had that name in the morning.

One limit stays: when an area leaves the list between one day and the next, the partner
knows that fewer than 3 members of that town are left.

With "Show where partner clubs can help" and the exchange with other clubs on, the page and
the open form show one sentence for each area of the partners, for example "3 members
available in the Bergamo area", and a button that opens the site of their club.

## Rules for developers

- Read contact details through the page's privacy checks. A template or an API response
  receives only what the helper shares.
- A position goes out as it is only with `show_exact_location`. In every other case use
  `area_centre()` in `apps/mutual_aid/geo.py`, for a distance and for a shape.
- A new contact detail needs its own choice, off by default.
- What visitors and partners read about helpers comes from `public_areas()`. Do not show or
  log what `helpers_in()` returns, not even the number.
