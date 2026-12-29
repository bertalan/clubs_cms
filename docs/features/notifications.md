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

Every notification email has an unsubscribe link that works without signing in. Users see
only their own history. Push needs the VAPID keys in the environment and the consent of the
browser.

### Adding a notification

1. Add the type to `NOTIFICATION_TYPE_CHOICES`.
2. Map it to a preference in `NOTIFICATION_PREFERENCE_MAP`. A type without a preference
   follows only the general email and push choices.
3. Call `create_notification()`. Never send the email directly, because that skips the
   preferences.

## Newsletter

Anyone can subscribe on the newsletter page and choose the categories. Editors write a
newsletter in the admin with the [email blocks](../content-model.md#streamfield-blocks) and
leave it as a draft, send it or schedule it. The [worker](../architecture.md#background-tasks)
sends the scheduled ones.

A newsletter marked as public appears in the archive for everyone. The others appear only
to a signed-in user whose email address is subscribed.

An editor must know what happens when a `NewsPage` is published. The site creates a
newsletter with the title and introduction of the article and hands it to the worker, which
sends it. It also creates a notification for the users who want news. Neither happens if a
newsletter with the same subject already exists, or if the article or a page above it is
restricted in the privacy settings of Wagtail.

Check the title and introduction before you publish: a sent email cannot be corrected.
