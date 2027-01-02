# Operations

How to configure, update, back up and check a ClubCMS site. For the first installation see [INSTALL.md](../INSTALL.md).

Commands start from the `clubcms/` folder. In production with Docker, a management command runs as `docker compose -f docker-compose.prod.yml exec -u app web python manage.py <command>`. `app` is the user of the site: without `-u app` the command runs as root, and the site cannot change the files it leaves until the next restart, when the container gives them back to `app`.

## Settings

The site reads its settings from environment variables. [`.env.prod.example`](../clubcms/.env.prod.example) is the file to copy; keep the real `.env` out of Git and readable only by its owner.

| Variable | Meaning |
|---|---|
| `DJANGO_SETTINGS_MODULE` | `clubcms.settings.prod` in production |
| `SECRET_KEY` | Long random text that signs sessions and links and encrypts the secrets of [two-step verification](#two-step-verification) and the [keys of outside services](#keys-of-outside-services). A new value logs everybody out and makes both unreadable: see `SECRET_KEY_FALLBACKS` |
| `ALLOWED_HOSTS` | Domains of the site, separated by commas. The first one is the main domain |
| `CSRF_TRUSTED_ORIGINS` | The same domains with `https://` |
| `DATABASE_URL` | `postgres://user:password@host:port/name`, or the same with `postgresql://`. Any other address stops the site. Percent-encode special characters in the user and the password: `@` is `%40`, `:` is `%3A`, `/` is `%2F` and `%` is `%25` |
| `EMAIL_HOST`, `EMAIL_PORT`, `EMAIL_USER`, `EMAIL_PASSWORD` | Mail server. The connection uses STARTTLS, on port 587 unless you change it |
| `DEFAULT_FROM_EMAIL` | Sender of every email. Without it the sender is `noreply@` and the main domain, and `check` prints a warning |
| `MONITOR_EMAIL`, `MONITOR_URL` | Who gets an email [when the site does not work](#know-when-the-site-does-not-work), separated by commas, and the address to ask. Without the second one it is `/health/` on the main domain |
| `WAGTAILADMIN_BASE_URL` | Public address of the site, used for the links in emails |

These are optional:

| Variable | Meaning |
|---|---|
| `TRUSTED_PROXY_IPS` | Addresses or networks (`10.0.0.0/24`) of the web servers in front of the application, as the application sees them, separated by commas. Default: `127.0.0.1` and `::1`. With an empty list all visitors share the same rate limits. `check` reports an empty list and any value it cannot read |
| `PRIVATE_MEDIA_ROOT` | Folder for the files without a public address. Default: `private_media/` next to `manage.py`. `check` gives an error if it is inside `media/` or `staticfiles/` |
| `MEMBER_EMAIL_LANGUAGE` | Language of the notification emails for members who have not chosen one: `en`, `it`, `de`, `fr` or `es`. Default: `en`. `check` gives an error for any other value |
| `NOTIFICATION_MAX_AGE_HOURS` | Age in hours after which a waiting notification or newsletter is no longer sent. Default: `48`. `check` gives an error for 0 or less |
| `STAFF_TWO_STEP` | Whether who can enter the admin needs [two-step verification](#two-step-verification): `required`, `optional`, or the day from which it is required, such as `2027-02-28`. Default: `required`. `check` gives an error for any other value, and until you correct it the site requires it |
| `SECRET_KEY_FALLBACKS` | Earlier values of `SECRET_KEY`, separated by commas. Sessions, links, two-step secrets and saved keys made with them stay valid |
| `DEMO_SITE` | `true` lets superusers [replace the whole site with demo data](#demo-site) and shows visitors the theme menu. Default: off. Never on a site with real members. [Demo site](#demo-site) has the other variables that begin with `DEMO_` |
| `VULNERABILITY_CHECK` | `false` turns off the [weekly check of the installed libraries](#known-vulnerabilities). Default: on |
| `FEDERATION_ENABLED` | No longer used: the switch is in the [site settings](features/README.md#functions-that-start-switched-off). Remove it only after the update, because the migration reads it once to know if the exchange was on |
| `FEDERATION_OUR_CLUB_CODE`, `FEDERATION_OUR_CLUB_NAME` | Code and name that identify this club to its partners |
| `VAPID_PUBLIC_KEY`, `VAPID_PRIVATE_KEY`, `VAPID_ADMIN_EMAIL` | Keys and contact for browser push messages |

`docker-compose.prod.yml` also reads `POSTGRES_DB`, `POSTGRES_USER`, `POSTGRES_PASSWORD` and `DOMAIN` from `.env`, and sets `TRUSTED_PROXY_IPS` itself.

Theme, contacts and search engine options are in the admin, under Settings > Site Settings. Payment providers are under Settings > Payment settings.

[`prod.py`](../clubcms/clubcms/settings/prod.py) sends browsers an HSTS header for one year that covers all subdomains. Before the first start, check that every subdomain of the domain works over HTTPS.

## Update a site

With Docker, run [`deploy/deploy.sh`](../clubcms/deploy/deploy.sh) on the server, from the `clubcms/` folder:

```bash
./deploy/deploy.sh            # lists the steps, changes nothing
./deploy/deploy.sh --apply    # deploys
```

With `--apply` the script does this:

1. Back up the database. If the backup is not valid, stop before any change.
2. Pull the code. Only a fast-forward is accepted.
3. Build the image `clubcms-app`, which the site and the worker share. The image of the running site stays as `clubcms-app:previous`.
4. Run `migrate` and `collectstatic`.
5. Start the services with the new image and wait until `web` passes its health check.

If step 4 or 5 fails, the script prints the last lines of the log, starts the earlier image with its static files and exits with an error. The database keeps the new migrations. If the earlier version does not work with them, restore the copy made in step 1, as described in [Backup and restore](#backup-and-restore).

Try the script on a test machine before you use it on a real site. When `deploy/nginx.conf` has changed, restart nginx yourself:

```bash
docker compose -f docker-compose.prod.yml restart nginx
```

`docker compose -f docker-compose.prod.yml logs` shows the last 50 MB of each service, the visits in the log of nginx included. To keep more, raise `max-file` under `x-logging` in the compose file.

To go back to the earlier version after a deploy that worked:

```bash
docker tag clubcms-app:previous clubcms-app
docker compose -f docker-compose.prod.yml run --rm web python manage.py collectstatic --noinput
docker compose -f docker-compose.prod.yml up -d --wait
```

Do not undo the migrations of the events back to `0015`, or to any number between it and `0020`. That deletes what only the newer version writes down: which PayPal payments were tests, the language of the guests, which registrations the site has cancelled, and the card numbers of deleted members in the book of the money. A later `migrate` does not bring them back. If the earlier version does not work with the new database, restore the copy made before the update, as described in [Backup and restore](#backup-and-restore). What people did on the site after that copy is then missing.

Without Docker the order is the same: back up, pull, `pip install -r requirements.lock`, `migrate`, `createcachetable`, `collectstatic --noinput`, `configure_sites`, `compilemessages`, `check`, then restart gunicorn and the worker together. Changes to the web server file and to the systemd units need a manual copy, a syntax test and a reload.

What the commands are for:

- `migrate` updates the database, creates the periodic jobs of the worker and copies the [themes](themes.md#from-the-folders-to-the-database) from their folders. With Docker it also runs each time a container starts: if it fails, the site and the worker do not start, and the log says why. The other commands go on with a warning, so `backups restore` can repair the site.
- `createcachetable` creates the cache table. The cache is in the database because all the processes must share it: it holds the counters of the rate limits.
- `collectstatic` copies CSS and JavaScript to `staticfiles/`. Restart the application afterwards, because it reads the list of files only once.
- `compilemessages` builds the `.mo` files from the translations. The repository has them already, and the Docker image takes them from there.
- `configure_sites` writes the main domain in the database. Pass `--domain=` to choose another one. On your own computer `scripts/dev.sh up` runs it with the address of the site, such as `localhost:8888`, and gives the same address to `WAGTAILADMIN_BASE_URL`: the links in the emails that you read in the log open your site.

### Once, before the update to Django 6.1.4

Earlier versions did not run all the [periodic jobs](#background-worker). After the update they start within an hour, so on a site with real members check four things first, on the version that is still online. A new site or a demo does not need this.

1. In the admin, under Registrations, filter by payment provider (bank transfer) and payment status (pending). Set to paid the registrations whose transfer has arrived. The first run marks the others that are past their payment deadline as overdue and, if the event is still to come, sends staff one notice for each. It cancels none of them. Who chose no bank transfer gets a deadline from the first run, and the site writes to those it can reach. Only for them it cancels the registration by itself after that day: staff decide about the others. If some of these people paid you in person, set their registrations to paid.
2. Run `python manage.py publish_scheduled --dryrun`. It lists the pages that go online or expire as soon as the job starts. Change or remove the date of the pages that must stay as they are.
3. Count the push devices that the first night deletes. They are those that no longer work, and those of members who have not signed in for 90 days. These members then find the push notifications off in their settings, and can turn them on again.

   ```bash
   python manage.py shell -c "
   from datetime import timedelta
   from django.db.models import Q
   from django.utils import timezone
   from apps.notifications.models import PushSubscription as Device
   limit = timezone.now() - timedelta(days=90)
   idle = Q(is_active=False) | Q(created_at__lt=limit) & ~Q(user__last_login__gte=limit)
   print(Device.objects.filter(idle).count(), 'of', Device.objects.count())"
   ```

4. Count the newsletter addresses written in more than one way, for example with and without a capital letter. The update keeps one subscription for each address, and going back does not bring the others back: a copy of the database does. The latest choice of the person counts. If the dates do not tell which one it is, the address stays unsubscribed.

   ```bash
   python manage.py shell -c "
   from django.db.models import Count
   from django.db.models.functions import Lower
   from apps.website.models import NewsletterSubscription as Subscription
   addresses = Subscription.objects.order_by().values(address=Lower('email'))
   print(addresses.annotate(rows=Count('pk')).filter(rows__gt=1).count())"
   ```

### Once, before the update that asks to confirm the newsletter addresses

From this update on, only the [addresses with a confirmation](features/notifications.md#newsletter) receive the newsletter. Nobody has confirmed yet, so at first a newsletter reaches no one, and 30 days after the update the site deletes the addresses that are still not confirmed. The site does not write to these people. If the club wants to tell them, the last newsletter before the update is the way: ask them to subscribe again after it. This counts them:

```bash
python manage.py shell -c "
from apps.website.models import NewsletterSubscription as Subscription
print(Subscription.objects.filter(is_active=True).count())"
```

Going back to the earlier version brings no deleted address back, and loses the confirmations: a copy of the database has them.

The same update deletes, from the first night, the card checks of the partners older than 90 days. It also starts to [delete the data of former members](features/membership.md#when-somebody-leaves-the-club). The first night only announces: the site writes to each person, and the home page of the admin has the list. Read it, because 30 days later the site deletes those people. Accounts that never became members are in the list too, if nobody used them for 12 months. Before the update, check that the emails of the site leave and that the site settings have the address of the club, under Contact: the answers go there. To keep them longer, change the months in the site settings, under General. In the first night it also empties the notes of the registrations to past events, deletes the guests without an account of the events that ended more than 12 months ago, and empties the names of the extra guests and the contacts of the passengers of the same events: there is no notice for these, and only a copy of the database brings them back.

### Once, after the update to Django 6.1.4

A site that was already online needs these steps once, in this order. A new site does not.

1. Run `restrict_translations` and read the list of translations more public than their original page. Then run it with `--apply` to restrict them. It comes first because visitors can read those pages until then. The command does not change the pages that it lists as `original more public, not changed` or `to check by hand, original not known`: decide about each of them. See [Privacy of the translations](i18n-seo.md#privacy-of-the-translations).
2. Save the media folder, in a place that only you can read. Steps 4 and 5 delete files, and a database backup does not contain them. Step 4 also saves photos again, at quality 90 and at most 4096 pixels wide or high: this copy is the only way back to the original files.
3. Run `rebuild_references_index`, then `update_index`.
4. Run `clean_photo_uploads` and read the list. Then run it with `--apply`: photos and cover images waiting for approval move to the private folder, the images of rejected photos are deleted, and all the other images with a GPS position in their file lose it. A photo to hide or delete that is used elsewhere on the site stays, and the list says where. The authors of photos with a position receive one email, if a gallery page is online, and have 90 days to [keep or delete it](features/contributions.md#where-a-photo-was-taken).
5. Run `remove_card_files` and read the list of old membership card images. Then run it with `--apply`. The site now draws the cards at each request.
6. Clear the cache: `python manage.py shell -c "from django.core.cache import cache; cache.clear()"`.
7. In the admin, edit every Gallery page, translations included, and choose the Root collection. Without it the page shows no albums.
8. Check the photos on the site, then delete the copy of step 2. It still holds the photos that wait for approval and the files with a GPS position.
9. List the texts sent by members that hold code for the browser. Earlier versions stored a text as it was typed, tags included; now the tags are shown as text. Do not open these pages or their preview: delete them from the list of pages, and ask the member to send the text again. A page where staff used an HTML block can be in the list too, and there is nothing to do for it.

   ```bash
   python manage.py shell -c "
   import re
   from wagtail.models import Page
   kinds = ['contributionpage', 'eventdetailpage', 'newspage']
   code = re.compile(r'<(script|iframe|object|svg|form)\b|\son\w+\s*=|javascript:', re.I)
   for page in Page.objects.filter(content_type__model__in=kinds).specific():
       versions = page, page.get_latest_revision_as_object()
       if any(code.search(str(list(version.body.raw_data))) for version in versions):
           print(page.pk, page.title)"
   ```

Run the commands as the user of the application, because new files belong to the user who runs them. The Docker command at the top of this page already does. Without Docker, use the user, the group and the `.env` file of the gunicorn service, never root:

```bash
systemd-run --wait --pipe --uid=USER --gid=GROUP -p EnvironmentFile=/path/to/.env \
    -p WorkingDirectory=/path/to/clubcms /path/to/venv/bin/python manage.py <command>
```

## Background worker

`python manage.py qcluster` must always run next to the web process, with the same settings, code and media folders. It sends the notifications and the newsletters, and runs the periodic jobs:

| Job | When |
|---|---|
| Notifications waiting to be sent | every 5 minutes |
| Pages with a publication or expiry date | every 5 minutes |
| Newsletters with a date, and the rest of those being sent | every 5 minutes |
| Notice to staff about the members who [ask for the deletion of their account](features/membership.md#a-member-asks-for-the-deletion), if nobody could be told at once | every hour |
| Cancellation of the registrations that nobody paid in time, notice to staff about those that they have to decide and the payments to check, then a question to PayPal about each payment it did not confirm, and to Stripe about each card payment that is still open. Message to who does not know until when to pay, and the free places to the waiting lists | every hour |
| [Backup of the site](backups.md), if one is due, or the weekly check of an earlier one | every day at 02:00 |
| Reminders of memberships that expire in 30 or 7 days | every day at 06:00 |
| Daily digest of the notifications | every day at 07:00 |
| Weekly digest of the notifications | Monday at 07:00 |
| [Question to the helpers](features/mutual-aid.md#the-question-to-who-already-offered-help) about people who are not members: one email each, 20 at a time | every day at 10:00, until everybody was asked |
| Deletion of notifications older than 90 days | every day at 03:00 |
| Deletion of the copies of contact form messages older than 90 days | every day at 03:05 |
| Deletion of the push devices that are no longer valid, or whose member has not signed in for 90 days | every day at 03:10 |
| Deletion of the photo positions that the authors did not confirm in time | every day at 03:15 |
| Deletion of the photos on hold for more than a day, whose sender did not answer | every day at 03:20 |
| Deletion of the requests for roadside help older than 90 days | every day at 03:25 |
| Deletion of the newsletter addresses that nobody confirmed in 30 days, if the newsletter is on | every day at 03:25 |
| Deletion of the card checks of the partners older than 90 days | every day at 03:35 |
| [Deletion of the data of former members and unused accounts](features/membership.md#when-somebody-leaves-the-club), and the notice of the next ones, with an email to each | every day at 03:40 |
| [Notes of the registrations to past events emptied; 12 months after the event, guests without an account deleted, names of the extra guests and contacts of the passengers emptied](features/events.md#after-the-event) | every day at 03:45 |
| Deletion of what has expired in the cache, for example the answers of the address search after a day | every day at 03:50 |
| Check of the installed libraries for [known vulnerabilities](#known-vulnerabilities) | Monday at 05:00 |
| Count of the members interested in the events of the partner clubs, if the exchange is on | every day at 04:00 |
| Events and roadside help areas of partner clubs, and the interest counts that they do not have yet, if the exchange is on | every hour |
| New load of the demo, only on a [demo site that reloads itself](#a-demo-that-reloads-itself) | every `DEMO_RESET_MINUTES` |
| Deletion of partner events that began more than 90 days ago | every day at 03:30 |

The times follow `TIME_ZONE`. The list is in [`schedules.py`](../clubcms/apps/core/schedules.py), and every `migrate` copies it to the database. A change made by hand to these schedules lasts until the next `migrate`. After a stop of the worker, each job that missed its time runs once.

A notification that has waited longer than `NOTIFICATION_MAX_AGE_HOURS` is not sent: it gets the status Skipped and the reason. For a digest the age counts from the day of the digest. `migrate` does the same before it creates the schedules, so the first start of the worker, or a start after a long stop, does not send old messages. A newsletter that waited longer gets the status "Stopped, too old", and an editor can send it again. The job for bank transfers marks as overdue also the unpaid registrations of past events, without a notice.

A registration to pay has a deadline, set with Days to pay in the payment settings, also if the person never chose how to pay. The job gives one, counted from its first run, to the registrations that have none, if the site has at least one way to pay, and tells the person. When nobody pays in time, the site cancels the registration and gives the place to the waiting list, but only if it is certain that the person knew the deadline and could pay: [the list of the other cases](features/events.md#payments) is with the payments. First it makes sure that no money is arriving. If Stripe or PayPal does not answer, it tries again every hour, and after a day it asks the staff. You find what it has cancelled under Registrations, with the filter Cancelled by the site.

Not everybody gets a message. The one with the deadline goes to guests with an email address and to members who want the emails about events. If it does not leave, for example because the mail server is down, the job tries again every hour, and the days to pay start when it leaves. The site never cancels the registration of who cannot be reached: at the deadline staff get a notice with the reason. The message that the site has cancelled a registration leaves once. If the mail server refuses it, nothing sends it again: for a member it has the status Failed among the notifications, for a guest the error is in the log. The page of the registration says it anyway.

If the page of Stripe or PayPal does not open, for example because of a wrong key, the home page of the admin says since when, and the site cancels nothing until a payment opens again or you switch that way to pay off. Who had no other way to pay gets all the days again as soon as there is one. A [demo site](#demo-site) sends no emails, so it cancels nothing either.

The site never cancels the registration of who chose a bank transfer. The payment status becomes Expired, the people keep their places and staff get a notice, as for every registration that they have to decide about. It goes once to everyone who can enter the admin, can change registrations and has an email address. It is part of the work, so it leaves at once and does not depend on the notification settings of the person. If it reaches nobody, the job tries again every hour and writes it in the log. The home page of the admin shows how many decisions wait. It opens a page with two choices: Transfer received (Payment received, if the person never chose a transfer), or Cancel the registration. The second one writes to the person, if the site can, and gives the places to the waiting list. The overdue registrations are in the admin, under Registrations, with the filter Overdue payment. A cancellation in the form of the registration, or its deletion, does the same.

A card or PayPal payment can arrive when the registration is already cancelled or deleted. The site keeps the payment, brings nothing back and sends staff a notice in the same way. The list of these payments opens from the notice and from the home page of the admin: refund the money on the site of the provider, then press I have refunded it, or No refund needed.

The same list holds three other cases. The first is a member who cancels a registration that is already paid, or closes the account: a bank transfer and money paid in person are there too. The second is a PayPal payment without an answer: PayPal did not say if the money moved, not even when the site asked again. The site asks every hour, each question in a task of its own, and staff get the notice when the doubt lasts more than an hour. Ask PayPal again does it at once. Until there is an answer, the person cannot start another payment for that registration. If PayPal never answers, look for the order on its site and press It has arrived or It has not arrived. The first makes the registration paid, if it still has its places, and the second lets the person choose again how to pay. Both write to the person. If the page says that PayPal calls the payment pending, the money can still arrive, also after It has not arrived: the site goes on asking, and a second payment appears in this list. The third is a payment of less than the price: accept it as it is, and the registration is paid, or refund it, and the person reads that it is still to pay.

The contact page and the open form of roadside help tell visitors that their message is kept for 90 days, so the worker must run. The worker also sends the requests for roadside help to the members: while it is stopped they stay Pending in the admin, under Mutual Aid. A message stays longer in the backups made while it was on the site. The site has no search by email address across its data: to delete the messages of one person, search the address under Contact messages in the admin, and the name under Mutual Aid.

Superusers see the queue and the failed jobs in the admin, under Settings > Maintenance. Restart the worker after every update, because it keeps the old code in memory.

Earlier versions needed `publish_scheduled` in cron. The worker runs it now, so remove that line from cron.

## Two-step verification

After the password, the login asks for a code from an app or for a passkey. Each person chooses which one and sets it up on the site, in the page `/en/account/2fa/`. Members can turn it on from their Settings page, and nobody forces them. For who can enter the admin, `STAFF_TWO_STEP` decides:

| Value | What happens |
|---|---|
| `required` | Who has not set it up goes to the set-up page after the login, and the admin stays closed until then. The password is enough to set it up, so an update locks nobody out |
| a day, such as `2027-02-28` | Until that day the admin opens and its home page says what is coming. From that day it is as with `required` |
| `optional` | Only who turned it on is asked. This is the value of the development settings |

On a site that already has staff, set a day one or two weeks ahead, then tell people. Restart the application after every change.

The check stands in front of every page of `/admin/` and `/django-admin/`, and of the staff functions on the public pages: photo moderation and the verification of members. It does not matter how the session was opened, so a session from before the set-up is asked too. An address or a login added in future is covered as well.

### When somebody cannot get in

1. The person uses one of the ten recovery codes. The site shows them once, at the set-up. Each one works once, and new ones can be made from the same page.
2. Without codes, a superuser opens the person under Members and presses **Reset two-step verification**. The person gets an email. Before doing it, call them: whoever has stolen a password may ask for a reset too.
3. When no superuser can enter, use the server:

```bash
python manage.py reset_two_step_verification USERNAME            # shows what the person has
python manage.py reset_two_step_verification USERNAME --apply    # removes it
```

After a reset the password is enough, and staff set up the second step again at the next login. Every reset is in the history of the member.

Five wrong codes in five minutes stop the codes of that account for the rest of the five minutes, from any address. The count is in the shared cache.

### When the site changes address

A passkey works only at the address where it was made. If the site moves from `club.example.com` to `example.org`, every passkey stops working. With and without `www.` it is the same address. Codes from an app and recovery codes keep working. Before the move, ask who has only a passkey to set up an app or to find their recovery codes; after it, they add a new passkey.

### Secrets

The database holds the secret of each app and the seed of the recovery codes, encrypted with `SECRET_KEY`. For the passkeys it holds only public keys. A copy of the database is not enough to make codes; a copy of the database together with `.env` is.

If you change `SECRET_KEY`, put the old value in `SECRET_KEY_FALLBACKS`. Without it, app codes and recovery codes stop working, passkeys do not, and the log says that a secret cannot be read. The people concerned then need a reset.

### On a demo site

The accounts of the demo members (`demo_…`) cannot turn it on, because many visitors may know their password and the first one with a phone would lock out the others. They are not asked for it either, even if you give one of them access to the admin. Your own accounts follow `STAFF_TWO_STEP` as on any other site.

## Keys of outside services

Staff type these keys in the admin, and the database holds them encrypted:

- the secret keys and the webhook secrets of Stripe, and the secrets of PayPal;
- the secret key of the CAPTCHA and the key of the maps;
- the access secrets of the [partner clubs](features/federation.md), in both directions;
- the secret key of the cloud storage and the recovery key of the [backups](backups.md).

They open only with the `SECRET_KEY` in `.env`. Somebody who has a copy of the database and also `.env` can read them, so keep the two copies in different places.

The other values are not encrypted, because they are not secret: the publishable key of Stripe, the client ID of PayPal, the site key of the CAPTCHA, the access keys of the partners (`pk_`). The password of the mail server and the private key of the push notifications are not in the database at all: they are in `.env`.

The admin does not show a saved key again. It says that one is there and, if it is long enough, how it ends. An empty field keeps it, a new key replaces it, and the box under the field removes it. The access secret for a partner club is on the page that opens when the site creates it, and nowhere else.

### When `SECRET_KEY` changes

1. In `.env`, write the new value in `SECRET_KEY` and the earlier one in `SECRET_KEY_FALLBACKS`. Restart the site and the worker.
2. In the admin, open the payment settings, the site settings, the backups and every partner club, and save each page as it is. A save encrypts the keys with the new value.
3. The secrets of [two-step verification](#secrets) are not written again. Before you remove the earlier value, ask who uses an app to set it up again.

Without the earlier value the site cannot read the keys. It works as if nobody had typed them: Stripe and PayPal are not offered, the public forms use only the protections of the site, the exchange with the partner clubs stops, and no copy goes to the cloud. The page of each key says that you have to type it again, and the log names the field. If the CAPTCHA is on, the site settings cannot be saved until you type its key or choose `Honeypot`. The unreadable keys stay in the database, and they work again if you put the earlier value in `SECRET_KEY_FALLBACKS`.

### Once, after the update that encrypts the keys

The update encrypts the keys that are already saved. The copies of the database made before it still hold them as they were typed: when the site works, make a new copy and delete those. If somebody else may have read one, create new keys in Stripe, PayPal and the CAPTCHA service, and a new key and secret for every partner club.

An earlier version of the code cannot read the encrypted keys. Before you go back to one, put them in clear with the present version:

```bash
python manage.py migrate website 0045
python manage.py migrate federation 0012
```

If a key cannot be read with the present `SECRET_KEY`, the command stops, changes nothing and says which one.

## Demo site

On a site where people try ClubCMS, set `DEMO_SITE=true`, run `migrate` and restart the application and the worker. Superusers then find **Settings > Reload the demo data**, which puts the demo back as new. Visitors find a menu in the footer to try the themes: the choice stays in their browser and does not change the site. Without `DEMO_SITE` there is no menu, and an old choice has no effect.

On a demo site:

- The button **Try as a member**, on the login page, lets a visitor in without an account. All the visitors use the same demo member, who cannot enter the admin.
- Nobody can sign up, or change the email address and the password of an account. Superusers can. One who forgot the password needs `python manage.py changepassword USERNAME` on the server, because the link to reset it would arrive by email.
- The site sends no push messages, also with the `VAPID_` keys, and members cannot turn them on.
- The site sends no emails, and its pages say so. Only superusers get some: about [known vulnerabilities](#known-vulnerabilities), and about files that a reload could not delete. `deploy/site-monitor.py` is a separate program and still writes to `MONITOR_EMAIL`.
- The site makes no [backups](backups.md) by itself, also if their page has a schedule, and sends no email about them. A superuser can still make one by hand. That copy has what visitors wrote, and a reload does not delete it.
- A bar at the top of every page leads to a note about what the site records. Set `DEMO_CONTACT` to an email address, a web address or a name: the note tells visitors to ask there. While it is empty the admin reminds superusers.

### Reload the demo data

The reload page lists what will be deleted and asks for the name of the site. The same from the command line:

```bash
python manage.py reload_demo            # lists what it would delete and load
python manage.py reload_demo --apply    # does it at once, without the worker
```

What happens, one reload at a time:

1. If the site does not reload itself, a copy of the database goes to `backups/` inside `PRIVATE_MEDIA_ROOT`. If it fails, nothing is deleted. The copy needs `pg_dump`, which is in the Docker image; without Docker it must be in the `PATH` of the worker, in the version of the server or a newer one. Only the last three copies stay.
2. Everything is deleted, and the demo is loaded again in English and Italian, in one database transaction. Visitors see the old site until the end. Who sends a form in the meantime is asked to try again in a minute. If anything fails, the database goes back to the old site by itself, without the copy. The background jobs go on, and the ones that end in the meantime save their result after the reload.
3. The domain is written again as `configure_sites` does, and the indexes are rebuilt.
4. Every file in `MEDIA_ROOT` and `PRIVATE_MEDIA_ROOT` that is not of the new demo is deleted, with the folders that remain empty, and the cache is cleared.

These stay: the superusers with their access and their two-step verification, the themes with the ones that are on, the settings and the list of the [backups](backups.md), the groups and what they can do, the test keys of the payment services, the background jobs, the warnings about the libraries, the notes about the last 20 reloads, and the demo photos, unless the software has newer ones. A site with live payments switched on, or with live keys in the Payment settings, refuses the reload.

The accounts of the demo members are made again, with the password in `DEMO_MEMBER_PASSWORD` if the worker has it. Nobody receives newsletters or notifications about the demo content.

If a file cannot be deleted, the home page of the admin says so, superusers get one email, and the next reload tries again. Look at the permissions of the two folders.

The page shows the progress and the result, and each step is in Reports > Site history. The details of an error are in the log of the worker. A request that the worker did not take within an hour is dropped.

To undo a reload, use the copy with the steps in [Backup and restore](#backup-and-restore). With Docker, take it out of the volume first:

```bash
docker compose -f docker-compose.prod.yml cp \
    web:/app/private_media/backups/demo_reload_DATE.sql.gz backups/
```

The copy does not have the image files. If the reload replaced demo photos, the old files are gone and after a restore those images are broken. `python manage.py load_demo --lang en --apply`, without `--flush`, gives them the new photos. It also adds the demo pages that are missing.

### A demo that reloads itself

With `DEMO_RESET_MINUTES=30` the site does the same reload every 30 minutes, so what visitors write does not stay. To turn it on:

1. Set the variable, run `migrate` and restart the application and the worker.
2. Reload the demo data once from the admin, with the name of the site. Until then nothing starts: the variable alone, copied by mistake to the site of a club, deletes nothing. The command `reload_demo` does not turn it on.

The reload by hand turns it on for this site only, with its exact list of `ALLOWED_HOSTS`. If the list changes, or the database goes to a site with another one, nothing starts, and the admin says so until a superuser reloads by hand there. A copy with the same list looks like the same site. Before a club starts from a copy of a demo, remove `DEMO_SITE` and `DEMO_RESET_MINUTES` from its `.env`.

The bar and the home page of the admin say how many minutes are left. When a reload is more than two minutes late, or two turns go by without a complete one, both stop promising a time and the admin shows a warning: check that the worker is running. The worker can start a reload up to half a minute late.

These reloads make no copy of the database, and they delete the copies of earlier reloads, because those have what visitors wrote. Superusers stay logged in, members do not.

After you change the variable, run `migrate` and restart the application and the worker.

To stop, remove the variable and do the same. A restart of the application, or `migrate`, is enough to stop the reloads: it cancels them in the database, where the worker looks before each one. Until you do one of the two, the site goes on deleting everything, so put no real data on it before that. A reload that is already running ends its work. The worker needs its restart too, because until then it sends no emails. To start again, a superuser must reload by hand another time.

A reload does not touch what is outside the program: the logs of the web server, and the copies made by `deploy/backup.sh` or by the monthly script. Those copies have what visitors wrote, so on a demo turn them off, and keep the logs for a few days only. The note for visitors says that they exist, and tells them to ask the contact how long they stay.

### Limits for visitors

A demo site limits what people send, so that nobody can fill the disk between two reloads. The limits on files are for everyone who uses the site, superusers too. The work of the site itself has none. `check` gives an error for a value it cannot use.

| Variable | Default | Meaning |
|---|---|---|
| `DEMO_PHOTO_MAX_MB` | 8 | Largest photo that a visitor can send |
| `DEMO_PHOTO_WIDTH`, `DEMO_PHOTO_HEIGHT` | 1920, 1080 | The site keeps a copy of the photo within these pixels, or the opposite for a vertical photo, and never the original |
| `DEMO_UPLOAD_MAX_MB` | 2 | Largest file of any other kind, and largest copy of a photo |
| `DEMO_UPLOAD_MAX_FILES` | 2 | Files in one form |
| `DEMO_UPLOAD_TOTAL_MB` | 50 | Space for the files of all the visitors between two reloads |

When the disk has less than 1 GB free, or less than a tenth of its size, the site takes no files at all. A form has at most 100,000 characters, and one address can send 300 forms in ten minutes; superusers do not have these two limits. The home page of the admin shows how much space the files take.

The web server must accept requests of `DEMO_PHOTO_MAX_MB` times `DEMO_UPLOAD_MAX_FILES`. The nginx files in `clubcms/deploy/` accept 21 MB.

## Backup and restore

| Copy | What it has | When to use it |
|---|---|---|
| [Backups of the site](backups.md), in the admin under Settings > Backups | Database, media and private files | Always. Send them to a cloud storage: they bring back the whole site, also on a new server |
| `deploy/backup.sh` | Database | Before an update: `deploy.sh` calls it. Also if the worker cannot run |
| The monthly script in `clubcms/deploy/` | Database | On a server without Docker that already has it. It does not need the site to work |
| The copy of a [demo reload](#demo-site) | Database | Only to undo that reload |

The first one starts by itself: after the update that brings it, the site makes a copy every week on its own disk, which needs the space of the media once more. To change that, open the page. It needs `pg_dump`, `pg_restore` and `psql` of the version of the PostgreSQL server or a newer one. They are in the Docker image; without Docker they must be in the `PATH` of the worker.

A restore of the first one is in [its guide](backups.md#restore). The rest of this section is about the scripts.

### The scripts

[`deploy/backup.sh`](../clubcms/deploy/backup.sh) saves the database of the Docker installation in `backups/`, checks that the copy is complete and deletes copies older than 30 days. The deploy script calls it too. For a copy every night, add this line to cron:

```text
0 3 * * * cd /path/to/clubcms && ./deploy/backup.sh
```

If you changed `POSTGRES_USER` or `POSTGRES_DB` in `.env`, export them before you run the script.

For installations without Docker, `clubcms/deploy/` also has a monthly backup script with a systemd service and timer. It keeps the last three copies, apart from the ones made at each update.

A database copy holds personal data and the site settings: protect it like a password and keep one outside the server. Data deleted on the site stays in the older copies: the position of a photo, for example, up to three more months in the monthly ones. It does not contain:

- uploaded images and documents (`media/`);
- private files (`PRIVATE_MEDIA_ROOT`);
- the `.env` file;
- the TLS certificates and the web server configuration.

Save `.env` too, apart from the database copy. Without its `SECRET_KEY` a restored database works, but the [keys of outside services](#keys-of-outside-services) have to be typed again, and who uses an app for two-step verification needs a reset.

Save the files of the Docker installation with:

```bash
mkdir -p backups
(umask 077; docker compose -f docker-compose.prod.yml exec -T web \
    tar czf - --exclude=private_media/backups media private_media \
    > backups/files_$(date +%Y%m%d).tar.gz)
```

The folder left out holds the [backups of the site](backups.md) on this server and the copies made before a demo reload, each one a whole database.

`backup.sh` does not delete these archives. To restore, use the same version of the code as the backup or a newer one. This replaces the current database, so make a copy of it first:

```bash
docker compose -f docker-compose.prod.yml stop web qcluster
docker compose -f docker-compose.prod.yml exec -T db dropdb --force -U clubcms clubcms
docker compose -f docker-compose.prod.yml exec -T db createdb -U clubcms clubcms
gunzip -c backups/db_DATE.sql.gz | docker compose -f docker-compose.prod.yml \
    exec -T db psql -U clubcms -q -v ON_ERROR_STOP=1 clubcms
docker compose -f docker-compose.prod.yml up -d
docker compose -f docker-compose.prod.yml exec -T -u app web tar xzf - < backups/files_DATE.tar.gz
```

Try a restore on another machine from time to time. A test restored with these commands also has the settings of the [backups](backups.md) of the real site, and starts to make copies by itself, in a [folder of its own](backups.md#more-than-one-server). Start only `web` at first, set the copies to "Never" under Settings > Backups, then start the worker.

## Web server

Start from [`deploy/nginx.conf`](../clubcms/deploy/nginx.conf). Any web server must:

- redirect HTTP to HTTPS and pass every request that is not a file to gunicorn, which must not be reachable from outside;
- set `Host`, `X-Forwarded-Proto` and `X-Real-IP` itself, replacing the values sent by the visitor. `X-Real-IP` counts only if the address of the web server is in `TRUSTED_PROXY_IPS`;
- leave out a `Content-Security-Policy` for the pages, or adapt it to the external services in [Architecture](architecture.md#external-services). The site sets none, and the example sets one only for `/media/`. The CAPTCHA needs `https://challenges.cloudflare.com` in `script-src` and `frame-src` for Turnstile, and `https://hcaptcha.com https://*.hcaptcha.com` in `script-src`, `frame-src`, `style-src` and `connect-src` for hCaptcha. The server itself must reach `challenges.cloudflare.com` or `api.hcaptcha.com` on port 443;
- serve `/static/` from `staticfiles/` and `/media/` from `media/`, with the headers of the example. In production Django does not serve `/media/`;
- accept requests of 21 MB, as in the example. One photo can be 10 MB, and the photos that a member sends together 20 MB;
- write no query string in its access log, as in the example: the address of a personal calendar holds a token that opens it.

The error log of nginx has no such setting: when the application does not answer, it still holds the full address, secret codes included. `error_log /var/log/nginx/error.log crit;` in the `server` block keeps these lines out, but the log then no longer says why the application did not answer, or that a request was too large.

`/health/` answers 200 when the application runs and the database answers, and 503 when the database does not. The reason is only in the log of the application. Like every page, it answers only to a domain in `ALLOWED_HOSTS` over HTTPS. A check that skips the web server must send `Host` and `X-Forwarded-Proto: https` itself, as the one in `docker-compose.prod.yml` does.

`PRIVATE_MEDIA_ROOT` must be outside `media/` and outside every folder the web server reads. Only the application and the worker need access to it. If you change the path on a running site, move the files first.

## Known vulnerabilities

Every Monday the worker asks [OSV](https://osv.dev), a public database, if the libraries of the site have known vulnerabilities. It sends only the names in `requirements.lock` and the versions installed on the server. OSV also sees the IP address of the server, as every service does. Packages added by hand are not checked.

A new vulnerability goes by email to every active superuser, once. The home page of the admin shows it to superusers until the library is updated. The email and the page give the version with the fix, if there is one: to get it, [update the site](#update-a-site).

If OSV does not answer, the log of the worker has a warning, nothing else changes and the check runs again a week later. The site never says that there are no vulnerabilities.

The check is on by default, because the sites that need it most are those that nobody follows. To turn it off, set `VULNERABILITY_CHECK=false` and restart the worker.

[`vulnerability-exceptions.txt`](../clubcms/vulnerability-exceptions.txt) lists the vulnerabilities that do not count, with the reason. The sites and `ci.sh` read the same file.

## Know when the site does not work

[`deploy/site-monitor.py`](../clubcms/deploy/site-monitor.py) asks `/health/` every two minutes and writes to `MONITOR_EMAIL`: one email after three failures in a row, and one after three good answers in a row. It has its own systemd service and timer and does not use the site, the database, the worker or the installed packages, so it works when they are down. The question goes through the web server of the same machine, and the certificate must be valid for the domain.

If the whole server stops, or loses its connection, nobody sends the email. Only a check from another machine can see that.

To install it, copy the units from `deploy/clubs.betabi.it/`, change the path of `.env`, the user and the group in the service, and run as root from the `clubcms/` folder:

```bash
install -m 755 deploy/site-monitor.py /usr/local/sbin/clubcms-monitor
install -m 644 clubcms-monitor.service clubcms-monitor.timer /etc/systemd/system/
systemctl daemon-reload
systemctl enable --now clubcms-monitor.timer
```

The service runs as the user of the application, and can write only in its own folder in `/run`. Do not change it to `DynamicUser=yes`: some servers load a library into every program that fails with temporary users, and the check would not start.

At each start, root copies the settings that the service needs, and no others, from `.env` to `/run/clubcms-monitor.env`, which only root can read. Start the service once, then send yourself a test email with the same settings, user and group:

```bash
systemctl start clubcms-monitor
systemd-run --quiet --wait --pipe --uid=clubcms --gid=www \
    -p EnvironmentFile=/run/clubcms-monitor.env \
    /usr/bin/python3 -I /usr/local/sbin/clubcms-monitor --test-email
journalctl -u clubcms-monitor -n 20    # the last answers
```

Without options the script asks once, prints the answer and sends nothing. The emails are in English. The count of the answers stays in memory, so that a full disk does not stop the emails: after a restart of the server it begins again. To stop the emails during a long maintenance, run `systemctl stop clubcms-monitor.timer`, and `start` afterwards.

## Useful commands

| Command | Use |
|---|---|
| `check --deploy` | Check the production settings |
| `publish_scheduled --dryrun` | List the pages that the worker is about to publish or expire |
| `sync_federation --dry-run` | List the partner clubs that a sync would contact |
| `clearsessions` | Delete expired sessions |
| `update_index` | Rebuild the search index |
| `rebuild_references_index` | Rebuild the list of where images and documents are used |
| `restrict_translations`, `clean_photo_uploads`, `remove_card_files` | [Once, after the update to Django 6.1.4](#once-after-the-update-to-django-614) |
| `fixtree` | Repair the page tree |
| `backups list`, `backups check`, `backups restore` | [Copies of the site](backups.md#restore): list them, check one, restore one |
| `build_demo_db`, `load_demo` | Demo content, never on a real site: see [INSTALL.md](../INSTALL.md#demo-content) |
| `reload_demo` | Put a [demo site](#reload-the-demo-data) back as new |
| `reset_two_step_verification` | Let in a person [who has lost the phone and the recovery codes](#when-somebody-cannot-get-in) |

## Tests

[`scripts/ci.sh`](../clubcms/scripts/ci.sh) runs the same checks on your computer and on GitHub Actions: deploy script syntax, Ruff, Django checks for development and production, missing migrations, translation files, links and commands in the documentation, known vulnerabilities of the packages (this one needs the network), and all the tests. GitHub Actions also runs them every Monday, because a vulnerability can come out on a day without commits. It uses the running development containers, or starts them and stops them at the end. The tests go through `dev.sh test`.

```bash
bash scripts/ci.sh                                     # everything, like the pre-push hook
bash scripts/ci.sh checks                              # everything but the tests
bash scripts/ci.sh tests 3/8                           # the third of eight groups of tests
bash scripts/dev.sh test apps/events/ -q --tb=short    # one app
```

Without arguments the tests run in groups at the same time, as many as half the processors and at most eight. Each group can take up to 2 GB of memory: `CI_JOBS=2 bash scripts/ci.sh` uses two groups, `CI_JOBS=1` none. Stopping the script also stops its tests.

GitHub Actions runs the checks and the eight groups at the same time, on nine machines. The job `checks` passes only if all of them pass: it is the one to require in the rules of the branch.

A new test file falls into a group by itself, because [`suite_groups.py`](../clubcms/apps/suite_groups.py) divides what pytest finds. To change the number of groups, change the list in [`ci.yml`](../.github/workflows/ci.yml). If one file takes minutes, add it to `SLOW` in `suite_groups.py`: its tests then go to different groups.

`dev.sh test` runs pytest in a temporary container with its own database. The site does not have to be running.

## Dependencies

`requirements.txt` has the accepted ranges. `requirements.lock` has the exact versions, and it is the file every installation uses. `requirements-dev.txt` and `requirements-dev.lock` add the packages for development and tests. To update:

1. Change the range, if needed.
2. Run `bash scripts/lock.sh` with the names of the packages to update. It needs Docker or Apple `container`, writes both lock files, and keeps the version of every other package. `--all` updates them all.
3. Rebuild with `bash scripts/dev.sh up` and run `scripts/ci.sh`.
4. Commit the files together.

When the check for vulnerabilities fails, `bash scripts/lock.sh <package>` installs the fixed version. If there is none and the site does not use the part with the problem, add the identifier and the reason to `vulnerability-exceptions.txt`, and remove the line when a fixed version comes out.
