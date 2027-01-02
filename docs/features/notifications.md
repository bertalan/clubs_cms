# Notifications and newsletter

These are two systems. Notifications go to accounts and follow the preferences of each user.
The newsletter goes to email addresses that subscribed, with or without an account.

## Notifications

`create_notification()` in
[`services.py`](../../clubcms/apps/notifications/services.py) writes one entry for each
recipient and channel in `NotificationQueue`. The channels are email, browser push and the
notification history on the site. The functions that deliver the entries are in
[`tasks.py`](../../clubcms/apps/notifications/tasks.py).

Users choose in the members area:

- whether they want email and push at all
- which kinds of notification they want
- how often: immediately, daily or weekly

Some messages never wait for the digest and do not count for the limit of five emails a day:
the tasks of the staff, a member who asks for help on the road, and the messages about the
person's own registration and payment, including a place that becomes free. The answer about a
[photo](contributions.md#messages-about-photos) can wait for the digest, but does not count for
the limit and is never dropped by it.

A digest shows the first 40 words of each notification and a link to the rest. A notification
without a link is shown whole.

The plain text of a notification and of a digest has the same addresses as the HTML: the full
address of each page, in the language of the member.

A digest leaves at most once. Its notifications become Sent just before the email leaves,
so if the worker stops at that moment the email can be lost, but it is not repeated. The
history on the site still shows them.

The history shows a notice once, with the channels by which it left and the time of the first
one. The queue keeps a row for each channel, and the file with the data of a member has them all.

A notification that does not go into a digest becomes Sending just before it leaves, so two
runs of the queue never send the same one. If the worker is killed at that moment, a run some
minutes later sends the notification again, only once. After a second stop it becomes Failed.
In the rare case that the first message had already left, the member gets it twice: for a
payment or a registration this is better than no message.

Every notification email has an unsubscribe link that works without signing in. Users see
only their own history. Push needs the VAPID keys in the environment and the consent of the
browser.

Every day the site deletes the devices that the push service reports as no longer valid, and
those of members who have not signed in for 90 days. The count starts again when the member turns
the device on. Notices do not count, so a club that sends none for months keeps its devices, and
a member who only reads the notices has to sign in from time to time. Nobody is told: the member
sees "Push notifications disabled" in the notification settings and can turn the device on again
there.

### Adding a notification

1. Add the type to `NOTIFICATION_TYPE_CHOICES`.
2. Map it to a preference in `NOTIFICATION_PREFERENCE_MAP`. A type without a preference
   follows the general email and push choices. Its unsubscribe link turns off only that type,
   and the member has no setting to turn it on again.
3. Call `create_notification()`. Never send the email directly, because that skips the
   preferences.
4. Pass the title and the body as lazy strings, or as functions such as
   `lambda: _("Spot available: {event}").format(event=event.title)`. They are evaluated for
   each recipient, in the language of that person. A string that is already translated is in
   the language of whoever caused the notification.

### The language of a person

Who signs up gets the emails in the language of the page with the form: the sign-up stores it in
`ClubUser.email_language`, also when it is the default language. Each member can change it in the
profile, under "Language of the emails", and staff in the admin, in the tab Notifications.

The field can be empty: for accounts made in the admin, for the ones older than this rule, and
for who picks the empty choice. Then it is the language of the Wagtail admin for who chose one
there, and `MEMBER_EMAIL_LANGUAGE` for everybody else. The empty choice of the profile says which
one that is. Every email, notification and newsletter to a person with an account asks
`get_email_language()`.

Some emails answer a form of the site: the link for a new password, the links to confirm an
address or to leave the newsletter. They follow the choice of the person too. Who has chosen
nothing, or has no account, gets them in the language of the page.

### The links of an email

An email has no page to start from, so every link and every image in it has a complete address.
The domain is the one of `WAGTAILADMIN_BASE_URL` or, for some pages, the one of their site in
Settings > Sites, and never the one of a request.

The links that an editor puts in a newsletter are completed when it leaves, so this is true also
for a newsletter that is already waiting. Its plain text shows the address in brackets after the
words of the link. In a template use `{{ url|complete_address }}` from `email_tags`, in Python
[`complete_address()`](../../clubcms/apps/core/email_links.py).

## Newsletter

The newsletter works only after the club has
[switched it on](README.md#functions-that-start-switched-off).

Anyone can subscribe on the newsletter page and choose the categories. The sign-up box of the
other pages leads there. An address has one subscription, also if it is written with other
capital letters: earlier versions could have two, and the update merged them. Whoever had
unsubscribed with one of the two spellings stays unsubscribed.

The site then sends one email with a link. The link opens a page, and only the button of that
page confirms, because mail filters open the links by themselves. Until then the address
receives no newsletter and no reminder, and after 30 days the worker deletes it. If the
worker was off for more than two days, or the site comes back from an older copy, the days off
do not count. The topics
chosen in the form count from the confirmation too: the email and the page name them, and
the page also names the ones that they replace.

The answer of the form is the same for every address, also for one that is already
subscribed, and each of them gets the same email. So nobody can find out who is subscribed. A
visitor can send the form 5 times an hour, and an address gets at most 3 of these emails a
day and 6 in 30 days, whoever asks for them. A demo site sends no email, and the page says so.

Staff cannot add an address or change it in the admin: only its owner can confirm it. They can
switch a subscription off, not on again. The
list of the subscribers shows when each one confirmed, or by when it must.

Whoever subscribed before the site asked for a confirmation counts as not confirmed. These
people get no newsletter and no request to confirm, and the site deletes their addresses 30
days after the update. Until then the home page of the admin says to whoever manages the
newsletter how many they are and on what day they disappear. To stay, a person subscribes
again and confirms. The box that members ticked in their account before this update subscribed
nobody, so it does not count: the lists start from zero.

The box "Subscribe to newsletter" in the privacy settings of the account shows whether the
address of the account receives the newsletter, and changes it:

- A verified address is subscribed at once, to the default categories if it had none. The
  link of the sign-up already proved that it belongs to the member.
- An address that is not verified gets the usual email with the link. The box cannot show its
  state and cannot unsubscribe it, because it could be the address of somebody else.
- The same box in the sign-up form sends the usual email, next to the one that verifies the
  address.

To leave, a person uses the link of any newsletter: one button and it is done. Whoever has no
newsletter at hand writes the address in the form "Unsubscribe from Newsletter" of the page.
The form removes nobody by itself, because anybody can write the address of somebody else: the
site sends that address an email with the same link. The answer is the same for every address,
and only an address that receives the newsletter gets the email. The limits are those of the
form to subscribe, with a count of their own. The box in the account needs no email.

Who left receives nothing, and the address stays for 12 months from that day (`LEFT_MONTHS` in
`apps/website/models/newsletter.py`). Then the job of every night deletes it, also while the
newsletter is off, together with the list of what was sent to it. The history of the admin keeps
its entries without the address, and the log says only how many were deleted. If the day is not
known, the 12 months start with the update. Who comes back and leaves again gets the full 12
months.

Editors write a newsletter in the admin with the
[email blocks](../content-model.md#streamfield-blocks) and leave it as a draft, send it or
schedule it. The [worker](../architecture.md#background-tasks) sends it. Without a text or a
picture the admin neither sends it nor schedules it, and says so. If the worker finds one all the
same, nobody receives it: it goes back to draft, with a line in the log.

The first run writes down the recipients in `NewsletterDelivery`, with the status Sending for
the newsletter. A run lasts up to 30 seconds, and every 5 minutes the periodic job goes on
from there until each address has an outcome. An address never gets the same newsletter
twice:

- If the worker stops while an email is leaving, nobody knows whether it left. That address
  stays in the status Sending and is not tried again.
- If the mail server refuses an address, the outcome is Failed and it is not tried again.
- If the mail server does not answer, the addresses keep waiting for the next run.
- If an editor sets a sent newsletter back to draft and sends it again, only the new
  subscribers get it.

A newsletter that waits longer than `NOTIFICATION_MAX_AGE_HOURS` stops with the status
"Stopped, too old" and a line in the log. The age counts from the moment somebody asked to
send it, or from its date if it is scheduled. Once the sending has started it counts from the
last address with an outcome, so a long list can take days, but an interruption of more than
two days ends it. The addresses that are left keep waiting: if an editor sends the newsletter
again, only they and the new subscribers get it.

Each email has a link that unsubscribes its address, without an account. The page asks for
a confirmation, and mail programs that offer an unsubscribe button use the same address.
Whoever comes from the site writes the email address in a form. The answer is the same for
every address, because it must not say who is subscribed. An address gets at most 3 of these
emails in a day and 6 in 30 days, whoever asks, and the answer says so without a number: it is
the same when the limit is reached. The links of old emails stay valid
after a new `SECRET_KEY`, if the earlier one is in `SECRET_KEY_FALLBACKS`. When an address is
already deleted, its old link says that it may be off the list.

A newsletter marked as public appears in the archive for everyone. The others appear only
to a signed-in user whose email address is subscribed.

### News pages

Publishing a `NewsPage` can write to two groups of people:

- The users who want news always get a notification. Each of them chooses this, and the
  channels, in the notification settings.
- The newsletter subscribers get an email only if the editor ticks "Send this article to the
  newsletter subscribers" on the page. The box is off in every new article and in every copy.
  The site then creates a newsletter with the title and introduction of the article and hands
  it to the worker.

With a publication date in the future, this happens when the page goes online. The box can
also be ticked later: the newsletter leaves with the next publication. Nothing is sent if:

- it was sent before for the same article, also with another title or in another language.
  For the newsletter the site knows it from the newsletter in the admin, so do not delete it
- the article or a page above it is restricted in the privacy settings of Wagtail
- the page goes online more than `NOTIFICATION_MAX_AGE_HOURS` after its date, for example
  because the worker was not running
- the page is an alias. Also, a copy with the same title and date as an article that is online
  causes no notification, so copying a whole section is safe

Another article can have the title of an old newsletter, for example the yearly meeting.
Check the title and introduction before you publish: a sent email cannot be corrected.
