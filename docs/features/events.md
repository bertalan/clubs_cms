# Events

The event is a page, `EventDetailPage`. Its registrations, price tiers and payments are in
[`apps/events/`](../../clubcms/apps/events/). The "Events area" page collects what belongs
to the signed-in user.

## Who can do what

| Action | Visitor | User | Staff |
|---|---|---|---|
| Read events, download the event or the public calendar | yes | yes | yes |
| Register for an event | with name and email, if the event is open to guests | yes, if their products allow it | same as a user |
| Save favourites | no | yes | same as a user |
| See and cancel their own registrations | on the page of the registration | yes | same as a user |
| Choose how to pay | on the page of the registration | for their own registrations | same as a user |
| See and edit all registrations | no | no | in the Wagtail admin |

A user without any product can register. A user with products needs one that gives the event
right. Each user has one active registration for an event, and it can include other people.

Registrations close when the deadline passes, when the event is full or when it is over. If
a price tier is marked as the deadline, it wins over the date written on the event.

Everybody can cancel until the event starts, and nobody gets money back from the site by itself:
see [Payments](#payments). Users do it in "My registrations", visitors on the page of the
registration: it opens a page that asks to confirm, because mail programs open the addresses by
themselves. Both go through `cancel_own()` in
[`cancellations.py`](../../clubcms/apps/events/cancellations.py). Who cancels gets an
email that says what happens to the money. The address of a visitor, or the account of a user, can
be in the hands of somebody else: then the person writes to the club. For a user it leaves at once,
in the language that the user chose for the emails or else in the one of the page, and the
settings of the notifications do not stop it, because it answers what the account has just done. What the staff decide goes with the
notifications instead, and there the setting "Event updates" counts.

Afterwards the page of the registration of a visitor says that it is cancelled and, while the staff
have to decide, what happens to the money. It does not say who cancelled it: the site does not
write that down.

Who is already registered, or on the waiting list, reads it in the favourites and in the list of
the events, and the address of the form opens "My registrations".

"My registrations" is an `EventsAreaPage`. Without one, users can still register: the event page
tells them so and, if there is something to pay, to write to the club.

A visitor gets a page below the event with the date, the places, the amount and the ways to
pay. Its address holds a signature and is the only way back to the registration: the page asks
to keep it, and the email repeats it. Who has the address can pay and cancel. Stripe and PayPal
get it too, to send the person back. The page shows no name, no email and no notes, and the site gives
none of them to the provider. The code is in
[`guests.py`](../../clubcms/apps/events/guests.py): every step starts from `registration_of()`,
which checks the signature, the event and that no account owns the registration. If the language
version that the guest used goes offline and another is online, the same address shows the
other one.

Every email to a guest is in the language of the page with the form, and so is the page that its
link opens: the registration keeps it in `language`. A registration without it, made by staff or
before this rule, uses the language of the event. In the code read `guest_language`.

With "Allow guest registration" off, in the original page of the event, a visitor is asked to
sign in. Users still register and can bring other people, and who has already registered without
an account keeps the page.

The site did not read this box before. Since the update it counts at once: an event where staff
had switched it off is closed to visitors without publishing the page again.

## Places

The limit of an event counts people. The registrant, each guest and the passenger take one
place each, in the statuses Registered and Confirmed. The code is
`EventRegistration.seats` and the query set in
[`models.py`](../../clubcms/apps/events/models.py): use it everywhere places are counted.

- A registration larger than the places left goes on the waiting list. It pays nothing until
  it gets a place.
- A registration larger than the whole event is refused.
- When a registration is cancelled, its places go to the waiting list in order of
  registration. A group that does not fit yet keeps its turn, and the places go to those
  after it. Every hour a job looks for free places that nobody has got, for example because the
  site stopped in between or staff have raised the limit.
- An event can be over its limit, for example with registrations made before the guests
  counted. Everyone keeps the place, and nobody is added until enough places are free.
- Staff can go over the limit in the admin: the form warns them and saves. Only the public
  form refuses.
- Who gets a place from the waiting list gets a message, also when staff change the status by
  hand.
- If a payment arrives or the status changes while the form of the admin is open, the new
  values stay: the form saves the other fields and says so.
- However staff cancel a registration, in its form, by deleting it or on the page of an
  overdue transfer, the person gets a message and the places go to the waiting list. Fewer
  guests, or a deleted account, free places too. The code is in
  [`cancellations.py`](../../clubcms/apps/events/cancellations.py).

A full event is closed, so nobody can join its waiting list.

## Beside the event

The page of an event shows the date, the place, the meeting point, the difficulty, the price and
the state of the registrations. A detail that the staff left empty is not there.

## On the home page

The home page shows the next three events. The staff can choose one as Featured event in the home
page, under Featured content: it comes first, with that name above its title, even if other events
are sooner. Each language shows its own page of that event. An event that has started, a draft and
a page that is not an event are ignored.

## Languages

An event has a page for each language, and it is still one event. The registrations made
from all the pages share the places and the waiting list, and each person registers once.
A registration keeps the page the person used. Search and count with
`EventRegistration.objects.of_event(page)`, never with `event=page` or
`page.registrations`.

One page is the original: the one the others were translated from. Without a record in
wagtail-localize it is the page in the default language. The original decides for every
language:

- the start and the end;
- if registration is open, and until when;
- the limit of places;
- the fees, the discounts and the price tiers;
- the difficulty.

wagtail-localize copies these fields to the translations and does not let translators
change them. The copy happens only when staff update the translations, and a page detached
from its original keeps its own values. The site then uses the values of the original on the
event page, in the registration form, in the price, in the messages and in the calendars.
The lists of events and the search show and order by the date saved on each page: after a
change of date, update the translations.

A favourite, the calendars, the RSS feed and the list sent to partner clubs also have each
event once. Calendars and feed use the language of the visitor, partners receive the
original.

Removing the page in one language moves its registrations to the original. They are deleted
with the last page of the event. Before that, the admin says how many registrations go with the
pages that staff are about to delete, also below them and in every language that goes, and how
many of them had a payment. It names nobody.

## After the event

A job runs every night at 03:45. The code is in
[`retention.py`](../../clubcms/apps/events/retention.py).

- The notes of all the registrations are emptied in the night after the event ends. They can
  say something about health, and only the organisers need them.
- The registrations of guests without an account are deleted 12 months after the event. Nobody is
  told: a guest has no account to keep. Those with a price or a payment stay for the accounts,
  without names, contacts, guest names and passenger. What stays is the event, the dates, the
  status, the number of people, the amount, and the IDs and the reference of the payment. The
  provider still knows who paid, by the ID.
- What a member wrote about who came along is emptied 12 months after the event: the names of the
  extra guests, and the name, email, phone and emergency contact of the passenger. The
  registration stays, with the number of people and the payment. Nobody is told.
- The rest of the registrations of somebody with an account stays until
  [the account goes](membership.md#when-somebody-leaves-the-club). This is also true of the link to
  a passenger who is a member.

An event without an end date counts as over 3 days after its start, so the notes of a weekend
are not lost on Saturday. If the languages have different dates, the latest one counts.

## Price

The final price starts from the base fee of the event:

1. The current price tier gives its discount. Tiers depend on the time left before the start.
2. An active member also gets the higher of two discounts: the one set on the event and the
   one given by the member's products.
3. The two percentages are added and never go above 100.

The passenger has a separate fee, set on the event. If only the passenger pays, the page of the
event shows that price. The code is `calculate_price()` in
[`utils.py`](../../clubcms/apps/events/utils.py): use it everywhere a price appears.

## Conditions of sale

The club writes its conditions of sale on a `SaleConditionsPage`, one for each language. They
are separate from the privacy notice, which the form only links.

- Who registers for an event where something has a price must accept the page in the language
  of the menu. If the club has not written it in that language, it is the one of the event.
  The button says it too: see [Payments](#payments).
- The registration keeps the text, word for word, and the date: the page can change or go.
  Staff read it in the tab Payment of the registration. Each text is stored once, in
  `AcceptedConditions`, and a row in use cannot be deleted.
- If the text changes while the form is open, the person is asked to read it again.
- Without a published page, or if the visitor cannot open it, nobody can register for an event
  with a price, not even who has a discount of 100%. The page of the event and the registration
  page say that the registrations will open later, and the lists show no button. The home page of
  the admin says why, with a link to write the page. When it is published the registrations open
  by themselves.
- A page in another language is enough: the form links that one, and the person accepts that text.
- Who has already registered can still pay, and who is on the waiting list still gets a free place.
  Staff can add a registration in the admin.
- A free event has no box. Its registrations, and the ones from before this, have no text.

The code is in [`conditions.py`](../../clubcms/apps/events/conditions.py).

## Payments

Stripe, PayPal and bank transfer are switched on in the payment settings, with separate
credentials for test and live mode. The help text of the Stripe fields explains how to
register the webhook. All three are off on a new site. With Stripe and PayPal off, a
registration can still be paid by bank transfer or in person, and the site still records an
online payment that had already started.

- A card or PayPal payment counts as paid only after the provider confirms it to the server.
  The page the browser returns to is never the proof.
- For a bank transfer, the site shows the account details and a reference. Staff check the
  bank account and mark the transfer as received in the admin. The payment settings refuse an
  IBAN whose check digits are wrong, without asking any outside service.
- The reference is `EVT`, the number of the event, the number of the registration and a letter,
  for example `EVT-42-1375-S`, so two registrations never have the same. The letter tells if a
  digit is wrong. Older references, like `EVT-00042-A7B3`, stay valid.
- A visitor pays in the same ways as a user. If the bank transfer is the only one, it starts with
  the registration and the email has the reference. If there is none, the page says to write to
  the club.
- Nobody can start a transfer when the event begins within a day: the page says to write to the
  club. A transfer started earlier keeps its reference and its deadline.
- Nobody can start any payment for an event that is over or offline in every language. Only a
  transfer started before goes on.
- Until the payment arrives, messages and pages say that the registration is received. They say
  confirmed when there is nothing left to pay.
- When a registration becomes paid, the person gets one message with the amount and the date,
  whether the provider or the staff report the payment. It leaves at once, like the message
  about the registration, unless the member has switched off the emails about events. Nothing
  is sent if the registration is free or has no place, or if the event is offline or has started.
- That message is the confirmation of the payment: amount, day, way of paying, reference, name of
  the club, and the sentence "This is not a tax document." The name is the legal one of the site
  settings, or the name of the site if the club has not written it. Who pays with the test keys
  reads there that it was a test and that no money has moved. The page of the registration says the
  same: for a member behind "See the payment" in My Registrations, for a guest at the address in
  the email. Both use `payment_details()`.
- The site writes down the day of the payment (`paid_on`) and of the refund (`refunded_on`). Staff
  can correct them in the tab Payment, for example with the day of the bank. Payments from before
  this have no day there: nobody knows it, so it stays empty until somebody writes it.
- Every registration to pay has a deadline, from when it gets a place: the days set in the
  payment settings, but never later than the day before the event, and at least a day. Within a
  day of the event the deadline is its start. Who chooses a bank transfer gets a new one, the
  first time only. Who loses the place and gets it again gets a new one too, and so does who had
  to wait for an answer about a payment. Without any way to pay on the site there is no deadline,
  because people pay in person.
- The days start again when staff set a payment back to pending, and also when the event moves to a
  later day. If it moves to an earlier one, they do for who had time until after the new date. The
  hourly job gives the new days and tells the person. Who chose a bank transfer keeps the deadline,
  or gets the day before the new date if that comes first, so that staff hear about it in time.
- They start again also for who could not pay until now and has fewer days left than a new
  registration would get: the event was offline in every language, or the site had no way to pay
  that worked. An hour or less without a page of Stripe or PayPal does not count.
- If staff write another deadline, the hourly job tells the person, as long as there is a day left.
- The form says by when to pay, and that a registration that is not paid by then cancels
  itself, if the site would do it.
- The button of the form says what there is to pay: "Register and pay 20.00 €", with the total for
  the people chosen in the form. For a group larger than the places left it says "Join the waiting
  list: 20.00 € if you get a place". Without JavaScript it says "Register and pay", without the
  amount, because the form can change it. With nothing to pay it says "Register". Right before it
  the page shows the event, its date and the total. Next to the price, here and on the page of the
  event, it says "Paid event".
- When the deadline passes, the site takes no new payment for the registration, also from who
  chose a bank transfer. The hourly job cancels it, if the site is certain: the place goes to the
  waiting list, as when staff cancel, and the person gets a message with the reason and the way to
  register again. The code is in [`transfers.py`](../../clubcms/apps/events/transfers.py).
- Certain means that the person was told the deadline, could pay until then and has paid nothing,
  and that nobody of the staff has settled the matter by hand. `why_staff_decide()` in
  [`closing.py`](../../clubcms/apps/events/closing.py) is the only place with this rule: the job,
  the pages, the messages and the admin ask it. In every other case the people keep their places,
  staff get one notice with the reason, and the page tells the person to write to the club:
  - the person chose a bank transfer, also if another way came after: it may be on its way;
  - the place is for free, or the event has no price any more;
  - the book of the money has something for it, or had before staff changed the payment;
  - staff have set the registration to confirmed;
  - the deadline is the start of the event, or the event has started;
  - a payment is in doubt, or less than the price, or the provider has given no answer for a day;
  - the event is offline, or the site had no way to pay until the deadline;
  - a page of Stripe or PayPal did not open for this person, or opens for nobody now, or belongs
    to an account that the club does not use any more. A way to pay that is off stops nobody else;
  - the message with the deadline has not left: the member does not want the emails about events,
    the guest has no address, the mail server was down, or it is a demo site. A message that did
    not say that the registration cancels itself does not count either.
- Who has paid a part cannot pay the rest on the site, which would ask for the whole price: the
  page and the message say how much the club has and to write to it.
- Who had paid and has to pay again, for example another price after a payment in cash, reads next
  to the ways to pay what the message says: to write to the club before paying again.
- A payment made with the test keys is no money. If staff set it back to pending, the person can
  pay the price on the site. But staff decide when the time is over, because the person got a
  confirmation of that payment.
- Who had opened the page of Stripe or PayPal has half an hour more to finish there, and the site
  cancels the registration an hour after the deadline. First it asks the provider. If the money is
  there, the registration is paid. Otherwise the site closes the page of Stripe, and if Stripe
  refuses, because somebody is paying, or nobody answers, it tries again an hour later. An order
  of PayPal needs no closing: only the site can take its money.
- Money that arrives all the same goes to the payments to check, which say that the site had
  cancelled the registration. To give the place back, staff change the status: the site asks for no
  second payment. Who gets the place back without having paid has all the days again.
- In the list of the registrations these say "Cancelled by the site: not paid in time",
  and there is a filter for them. The page of the payments to check and, for a week, the home page
  of the admin say how many they are (`closed_by_site_at`).
- A payment made with the test keys of Stripe or PayPal goes through the same steps as a real one.
  The list of the registrations says "Paid (test)", with a filter for these, and so do the page of
  the registration, the file with the people of an event and the payments to check. A bank transfer
  is always real money, also in test mode.
- The question before cancelling says what happens to the money: paid, in doubt, or a transfer
  that may be on its way. When the event has started the button is not there. Who waits for a
  place reads the price "only if a place becomes free".
- A payment never gives or gives back a place. If it arrives for a registration that is
  cancelled, deleted, already paid or for an event that is offline, the site writes it down
  as a `LatePayment`, and staff get a notice and decide. Every payment goes through
  `record_payment()` in [`payment.py`](../../clubcms/apps/events/payment.py), which accepts
  the same payment more than once.
- The site writes down what the provider really took, in `paid_amount`. If it is less than the
  price, for example because staff changed it while the page of the provider was open, the
  registration is not paid: staff find the payment in the same list, and accept it as it is or
  refund it. Until then the person cannot pay again. After the refund the person gets a
  message that says so, and can pay again.
- When somebody cancels their own registration, or closes the account, staff find each payment
  that the club still has in the same list and decide about the refund. This is so also if staff
  had set the payment to pending.
- For PayPal the status of the capture counts, not the one of the order. Completed is paid.
  Declined, failed or refunded, or a capture that PayPal refuses, is not paid. Everything else
  is in doubt: a pending capture, no answer, an error.
- If PayPal does not say whether the money moved, the site asks again every hour. Until then
  the payment is in the same list, and the person cannot pay a second time: their own list of
  registrations has no "Pay", only the way to the page that explains it. The site takes the
  money of an order only while the registration still waits for that order. Staff can also look
  on the site of PayPal and say in the list if the payment has arrived. The list says when PayPal
  calls the payment pending. After "It has not arrived" the person can pay again, and the site
  goes on looking at the order: as long as PayPal calls it pending, otherwise for a week. It
  takes no more money there.
- Stripe cannot be switched on without its webhook secret, because Stripe could not tell the
  site about a person who pays and closes the page. A site that already had it on without the
  secret goes on, and the home page of the admin asks for it.
- Every hour the site also asks Stripe about the card payments that are still open. If staff set a
  card or PayPal payment to pending by mistake, the same job asks the provider and the
  registration is paid again. To say that the money went back, staff set the payment to refunded.
- The site closes the Stripe page that is still open when the registration is cancelled or paid
  in another way, also when staff set it to paid by hand, and when the person opens another
  card or PayPal payment. If somebody has just paid there, the payment is written down. If
  Stripe keeps the page open, for example during a payment, the site tries once more after five
  minutes.
- With more than one site, a payment goes into the account of the site that the event belongs to:
  its keys open the page of Stripe or PayPal, ask the questions of the hourly job and close the
  page. So do its bank account and its days for a transfer. The code asks `payment_settings_of()`
  and never the site of the request.
- The address of the Stripe webhook is the same on all the sites and on each of their domains.
  Each site has its own signing secret. The site tries the secrets one by one, and reads the
  message only after one of them fits. Then the payment counts only for an event of that site. For
  an event of another site it goes to the payments to check, so the account of one site cannot
  mark as paid a registration of another.
- Two sites can share one Stripe account, with a webhook each or with one for both. The session
  says which site opened it, and the other site does not write it down. Until the right site has
  heard of the payment, Stripe gets an error as the answer, so it tries again. Stripe shows these
  first attempts as failed. If nobody has heard of the payment a day later, for example because a
  secret is wrong, it goes to the payments to check and staff get a notice.
- What staff mark as paid by hand is never the payment of an open order. If the provider then
  takes money too, staff find a second payment in the list. Only after "It has arrived" the site
  completes the payment with the ID that the provider sends later.
- If the registration is paid or cancelled while the provider opens its page, the person is not
  sent there and sees the registration instead.
- The site makes no refunds. Staff refund with the provider or the bank, then update the
  registration, or press the button in the list of the payments to check.

## The people of an event in a file

The list of the registrations has the name of who registered, also without an account, and below
the number of people the names of the guests. In the form each member has the number of the card
next to the name, or the day when the account was made if there is no card: two people can have
the same name.

The list can be filtered by event: each event is there once, with the
registrations from all its languages. "Export the people of an event" then makes a spreadsheet
with the registrations of the list: name, status, number of people, names of the guests,
passenger, payment and notes. It has no email, phone or emergency contact: those stay in the
registration.

It needs the permission "Can export the people registered for an event" besides the one to see
the list. Nobody has it at the start except the superusers. Reports > Site history says who made
a file, when, and with how many registrations.

## The book of the money

The site writes down each movement of money for an event as a `MoneyMovement`: what the club
received, and what it gave back as an amount below zero. A row has the day, the site, the amount,
the provider with its ID, the reference of the transfer, the title and the day of the event, the
name as staff see it in the list, and the number of the membership card. Only [`ledger.py`](../../clubcms/apps/events/ledger.py)
writes these rows, in the same transaction as the change that they tell about.

- The money that a provider reports is there from when it arrives, also if staff still have to
  decide about it. The same message twice is one row. Only a refund balances it. If staff set the
  payment to pending, or give the place for free, the money is still in the book, and the payment
  keeps its provider and its ID.
- When staff set a payment to paid, the site writes down what is missing up to the price. After 50
  by card for a price of 80 that is 30. If nothing is missing it writes nothing.
- When staff say that a bank transfer has arrived, the site writes down the whole price. If the
  club already had money by card or PayPal for that registration, staff find it in the list of the
  payments to decide about. If the club had only a part of the price, the page has two buttons: one
  for a transfer of the missing part, which writes down only that and keeps the first payment, and
  one for a transfer of the whole price.
- A refund in that list takes back only that payment. If staff set the registration itself to
  refunded, everything that the club still has of it goes back. A second payment, or one that was
  less than the price, stays until staff decide about it.
- What staff wrote by hand they can take back: with pending, or with a place for free. This is a
  correction of that day, so the month that the accountant already has stays true. If they set the
  payment to paid again, that is on that day too, unless they write another one.
- The price is not the money. If the price and the money are not the same, or if a change in the
  form cannot change the money, the form says so and how to put it right.
- A row never changes its amount or its day. When staff correct a payment, one row takes the old
  movement back and another writes the right one. Both say "Correction" and the day when they were
  written. A wrong day, provider or reference is corrected on the day where it was, also after a
  refund. If there is more than one payment, the new day is for the one that the registration shows.
- Staff cannot delete a registration for which the club has money: nobody could decide about it or
  write down a refund any more. They can cancel it. After the refund, or if the payment had the
  test keys, they can delete it.
- The same goes for the page of an event, which takes its registrations with it: alone, in a list
  of pages or below a page that staff delete. The admin keeps them all and names the events.
  Staff can unpublish the page. They can delete one of its languages: the registrations go to
  another one.
- The rows stay when the registration, the member, the event or the site is deleted. The name
  follows the registration: if staff give it to somebody else, the rows have the new name. It goes
  away with the registration, with the account of the member, and for a guest 12 months after the
  end of the event. The amounts stay.
- The number of the membership card (`member_number`) is the one of the day of the payment, and it
  stays when the name goes: the accountant finds the member by it in the register of the club. Who
  paid before getting a number has it from when the name goes. A guest has none. A number in
  the book counts as used, also after its member is deleted: the site does not give it again, and
  the model of the member refuses it for somebody else (`ClubUser.clean_fields`).
- A place that staff give for free is not in the book, also if the registration has a price.
- "Paid" with an amount of 0 would be in no file for the accountant, so the form does not save it
  and says what to do: write the amount, or choose "Free" as the provider. An older registration
  like that can still get other changes.
- A payment made with the test keys has its rows too, with a mark (`is_test`), and the payments to
  check have the same mark. It comes from the provider: Stripe says it with the payment, and for
  PayPal it is the address that took the money. The setting of the day does not count, so the
  refund of a test is a test also after the club has gone live, and the site asks PayPal about an
  order in doubt with the keys that it was made with. Older rows have the mark if Stripe wrote it
  in the ID of the session. The older tests of PayPal look like real payments: nobody can know it.
- Test money is no money. When staff set a payment to paid, the site writes down the whole price
  also if the person had paid it with the test keys, and the page says so.
- The rows for the payments from before this book come from the registrations and from the
  payments to check. Where nobody had written the day, it is the one of the registration, and the
  row says that the day is not sure.

## The payments in a file for the accountant

The list of the registrations has "Export the payments", for who has the permission "Can export
the payments for the accountant" besides the one to see the list. Nobody has it at the start
except the superusers: give it to a group in the settings of the admin, under Groups.

The person chooses the first and the last day. The file is a spreadsheet (`.xlsx`) with one row
for each movement of the book in those days:

- What arrived is above zero and what the club gave back is below zero, each on its own day. A
  payment of December refunded in January is in the file of December with the one and in the file
  of January with the other, so the totals of two files add up.
- The last row is the total. If there are payments of more than one site, each site has its own
  total before it.
- Also the payments of cancelled registrations are there, the second payment of somebody who paid
  twice, one that was less than the price, and one whose registration no longer exists.
- "Written down on" is the day when the site got to know it. If it is later than the day of the
  movement, somebody has corrected a payment or written an earlier day. For the payments from
  before the book it is the day when the site got this version.
- A payment that PayPal has not confirmed is not there.
- What was paid with the test keys is not there. The page says how many payments it leaves out in
  the chosen days. If somebody chooses other days and has not read the number for them, the page
  says it first, and the file comes with the next click.

The refunds are the ones that staff wrote in the site: see above. Reports > Site history says who
made a file, when, and for which days. The code is in
[`accounts.py`](../../clubcms/apps/events/accounts.py).

## Privacy

- The public calendar and the event file contain the event and nobody's name.
- The personal calendar contains the favourite events of one user and has a private address.
  The profile shows the address to its owner, with a button to copy it. Whoever has the
  address sees these events without a login, so another button replaces it: from then on the
  earlier addresses do not work, also the ones made with an earlier `SECRET_KEY`.
- The passenger's name is typed by hand. Staff can link a passenger to a member in the
  admin. The phone must be a phone number, as in the other forms, and the email an email
  address, also in the admin, where the same is true for the email of a guest. An address that
  was wrong already does not stop who changes something else.
