# Backups of the site

The site makes copies of itself and can send them to a cloud storage. Superusers choose where and how often, in the admin, under Settings > Backups. The background worker makes the copies, so [it must run](operations.md#background-worker).

A new site makes one copy every week and keeps four, on its own disk. Those copies help after a mistake, and are lost with the server. For a real backup, send them outside. A [demo site](operations.md#demo-site) makes none by itself.

Other copies exist too: [which one to use when](operations.md#backup-and-restore).

## What is in a copy

- The database, without the sessions, the cache and the queue of the worker.
- The images and the documents (`media/`).
- The private files (`PRIVATE_MEDIA_ROOT`), without the copies themselves.
- A list with the date, the versions, the migrations, and the size and the SHA-256 checksum of every file.

A copy has the personal data of the members. What somebody deletes on the site stays in the earlier copies until they are deleted too.

The `.env` file is not in a copy: keep it somewhere else, away from the copies. Nor is the configuration of the web server.

Each different file is stored once. A new copy sends the database and only the files that no earlier copy has. Its list names all its files, so each copy restores the whole site without the others.

## Send the copies to a cloud storage

The site works with Amazon S3 and with the services compatible with it.

1. At the service, create a bucket only for these copies. It must not be public.
2. Create a key that can read, write, list and delete the files of that bucket, and nothing else.
3. In the admin, create the recovery key. Print it, keep the paper away from the server, and type its last eight characters to confirm.
4. Choose the cloud storage, fill in the address, the region, the bucket and the key, and press "Save and test the connection".
5. Press "Make a copy now". The first copy sends everything and can take hours.

Two settings of the bucket matter:

- With versioning, the service keeps the deleted files and you pay for them. Turn it off, or add a rule that removes old versions. A rule that keeps them for some weeks also protects the copies from somebody who enters the server.
- Add the rule that removes incomplete uploads after a few days. A copy that stops halfway can leave some.

Do not let a rule of the bucket delete the files by age: old files are part of new copies.

### The recovery key

Everything is encrypted on the server before it leaves. The recovery key opens it, and nobody can open the copies without it. The site shows the key once and keeps it in the database, encrypted with `SECRET_KEY`.

If you replace the key, the next copy sends everything again, in a folder of its own. The earlier copies still need the earlier key. The site deletes them when there are enough good copies with the new one. Until then keep both papers. The name of the key, on the page and on the paper, says which is which.

### More than one server

A test server made from a copy has the keys of the real site. So each installation writes in a folder of its own, for example `site-1a2b3c4d5e6f`, and never deletes anything outside it.

The name of the folder comes from a number in `backups/installation` inside `PRIVATE_MEDIA_ROOT`, from the database (the PostgreSQL server, its address and the name of the database; `localhost`, `127.0.0.1` and `::1` count as one address) and from the address of the site (`WAGTAILADMIN_BASE_URL`). If one of them changes, for example with a new domain or a new major version of PostgreSQL, the site starts a new folder and sends everything again. It does not touch the earlier copies any more. They hold personal data, so delete them when there are enough new ones:

- In the cloud, delete them yourself at the service. The page of the backups counts them and `backups list` shows them.
- On this server, use the list "Old copies on this server" on the page of the backups. `backups list` shows it too. These copies are not encrypted. If you linked an old folder with the one in use, in either direction, it is not in the list, because the site still needs those copies.

Two sites have the same folder only if all of this is equal. That is the case for a server cloned whole, or for a snapshot of the database that runs at the same address with a copy of the private folder. The site cannot recognise such a clone: before you start it, change its `WAGTAILADMIN_BASE_URL` or turn its copies off.

## What the site checks

- Before a copy, that the disk of the server has room, because the database is often there too. Copies that stay on the server leave a tenth of the disk free, up to 10 GB. A copy for the cloud only needs room for the database while it works, and leaves 500 MB.
- After a copy, the size and the checksum of what it sent, and that PostgreSQL can read the database. A copy counts only after this check.
- Every week, one copy again. On the disk it reads all the files. From the cloud it reads the database and a thirteenth of the files, so that everything is read in about three months. If the copy of that night took long, the check waits for the next night.

The oldest copies are deleted only after a new one has passed the check. If an automatic copy fails, the site tries again every night. The home page of the admin says so and the superusers get one email, then one more when the copies work again. The page also warns when no copy has arrived in time and when the worker is not running.

## Restore

A restore replaces the whole database and the files that differ. Files that only this server has stay where they are. The command shows what it would do, and acts only with `--apply`.

You need the code of the site, of the same version as the copy or a newer one. For a copy in the cloud you also need the recovery key and the key of the service. The command asks for the two secrets. A script can put them in `BACKUP_RECOVERY_KEY` and `BACKUP_S3_SECRET`.

Stop the site and the worker first. The command refuses to start while something is connected to the database, but it cannot always see the site: between two visits it may have no connection.

### On the same server

Without Docker, stop gunicorn and the worker, then run the commands [as the user of the site](operations.md#once-after-the-update-to-django-614). The command refuses root, also for `list`: the site could not open the files that root makes.

```bash
python manage.py backups list
python manage.py backups restore latest            # shows what it would do
python manage.py backups restore latest --apply
```

With Docker:

```bash
docker compose -f docker-compose.prod.yml stop web qcluster
docker compose -f docker-compose.prod.yml run --rm web python manage.py backups list
docker compose -f docker-compose.prod.yml run --rm web python manage.py backups restore latest
docker compose -f docker-compose.prod.yml run --rm web python manage.py backups restore latest --apply
docker compose -f docker-compose.prod.yml up -d
```

In place of `latest` you can write a name of the list. `latest` is the last copy of this installation, if there is one.

The command first downloads everything and checks it. Then it saves the site as it is, prints how to go back, and replaces the database, all at once or not at all. If something fails later, it prints again how to go back, and you can also run the same command once more. With Docker, write `docker compose -f docker-compose.prod.yml run --rm web` before the command that it prints. The last two copies made before a restore stay: `--from before-restore` shows them.

If you try more than once, each attempt also saves what the last one left. So the copy made before the first restore stays too, until a superuser starts the copies again. The command prints its name every time.

### On a new server

1. Follow [INSTALL.md](../INSTALL.md) up to the point where the site would start. Put the saved `.env` in place. Without it write a new one: the site works, with the limits below.
2. Have an empty database. With Docker, `docker compose -f docker-compose.prod.yml up -d db` is enough. Without Docker, create it, and install the client programs of PostgreSQL 16 (`pg_dump`, `pg_restore` and `psql`).
3. Say where the copies are, because the new site has no settings yet:

   ```bash
   python manage.py backups list --from s3 \
       --endpoint https://s3.example.com --region eu-south-1 \
       --bucket club-backups --folder my-club --key-id KEYID
   ```

   For Amazon S3 leave out `--endpoint`. The address, the region, the bucket and the folder are also on the paper of the recovery key, if the cloud was already set when you printed it. With Docker, write `docker compose -f docker-compose.prod.yml run --rm web` before `python`.

4. Run `backups check latest`, then `backups restore latest`, then the same with `--apply`, each with the options of step 3.
5. Run `createcachetable`, `collectstatic --noinput` and `configure_sites`, then start the site and the worker.

For a copy that you have in a folder, use `--from folder --path /path/to/copies`. On the old server that is `backups/site` inside `PRIVATE_MEDIA_ROOT`. For a bucket that you downloaded, it is the folder that has the one of the recovery key inside.

If more than one installation made copies there, `latest` is not enough: take the name from the list. The last column says which installation made each copy, and `backups restore` without `--apply` shows the address of its site.

### When the command refuses

- Some files of the copy are missing or damaged. The command lists them. Choose another copy, or add `--skip-damaged-files` to restore the database and all the other files.
- The copy has migrations that the code does not know. Usually a newer version made it: install that one. If your code is the newer one and has lost an app since then, add `--accept-unknown-migrations`.
- PostgreSQL has too few locks, because a restore is one long transaction. The command says which value `max_locks_per_transaction` needs. The default, 64, is enough only while nothing else uses the server. The Docker files set 256: on your own server set the same in `postgresql.conf` and restart PostgreSQL. If the same PostgreSQL server also has the databases of other sites, restore at a quiet hour: they all share the room for the locks, and while it is full they get errors too.
- The disk is too full. A restore needs room for the database of the copy, for the files that change and for the copy of the site as it is now, and leaves 500 MB free. `--no-safety-copy` needs less space, but then there is no way back. PostgreSQL also needs room for the new database, which the command cannot check. If it runs out, the database stays as it was.

### After a restore

- Everybody has to log in again.
- The site makes no copies, neither at night nor with the button, because it may be a test. On the real one, a superuser opens Settings > Backups and answers the question there. On a test, leave it without an answer.
- After that answer, a site restored on the same server goes on with its copies as before. On a new server it starts a [folder of its own](#more-than-one-server), and the copies of the old server stay until you delete them.
- The admin lists the copies made until that day. `backups list` shows the later ones too.
- Notifications that were waiting on that day, and are not older than [`NOTIFICATION_MAX_AGE_HOURS`](operations.md#settings), leave when the worker starts.
- With another `SECRET_KEY`, type the [keys of outside services](operations.md#keys-of-outside-services) again. Who uses an app for two-step verification needs a [reset](operations.md#when-somebody-cannot-get-in).

Try a restore on another machine from time to time.

## When the folder belongs to root

If something made `backups/` inside `PRIVATE_MEDIA_ROOT` as root, the site cannot open it. It makes no copies, and says so on the page of the backups, on the home page of the admin and in an email. Give the folder back to the user of the site, for example `www-data`:

```bash
sudo chown -R www-data: private_media/backups
```

With Docker, `docker compose -f docker-compose.prod.yml restart web` is enough, because the container takes its folders back when it starts. The next night the site makes a copy.

## The format

A copy can be read without this project, by anyone who has the recovery key.

```text
site-<installation>/copies/<date>-<number>/database.dump    pg_dump --format=custom
site-<installation>/copies/<date>-<number>/manifest.json    written last: without it there is no copy
site-<installation>/files/<2 characters>/<64 characters>    one for each different content
```

On the server the name of a file in `files/` is its SHA-256 checksum. In the cloud everything is inside a folder with the name of the recovery key, and the name of a file is the HMAC-SHA256 of the checksum. So the names say nothing to the service. It still sees how many files there are and the exact size of each one, because the encryption adds a known number of bytes. Somebody at the service who already has a photo can guess from its size that the site has it too.

An encrypted file, version 1:

| Bytes | Content |
|---|---|
| 7 | `CLUBCMS` |
| 1 | Version of the format: 1 |
| 32 | Salt, random for each file |
| the rest | The content in pieces of 1 MiB, each encrypted with AES-256-GCM and 16 bytes longer |

- The recovery key is 20 random bytes, written in base32 with a checksum at the end.
- The key of a file is HKDF-SHA256 of the recovery key, with the salt and `clubcms backup 1 file` as info. The key for the names has no salt and the info `clubcms backup 1 file names`. The name of the recovery key is the first 12 hexadecimal digits with the info `clubcms backup 1 name`.
- The nonce is the number of the piece in 11 bytes, then a byte that is 1 in the last piece and 0 in the others. A missing, moved or added piece does not open.
- The additional data is the name of the file, from `copies/` or `files/` on. The service cannot put a file in place of another.

The code is in [`sealed.py`](../clubcms/apps/core/backups/sealed.py) and [`recovery_key.py`](../clubcms/apps/core/backups/recovery_key.py). A test has a file of version 1 that must always open. For a change, add a version and keep reading the old one.

## Add a destination

A destination is a class with five methods, `send`, `list`, `fetch`, `delete` and `test`, in [`backups/destinations/`](../clubcms/apps/core/backups/destinations/__init__.py). It moves files that are already encrypted and knows nothing of what they are. `send` must leave either the whole file or none.

1. Write the class. Give every error a `Problem`, which has the sentence that people read. Never put a key in it.
2. Add its fields to `BackupSettings`, with a `SecretField` for the secrets, and its name to `Destination`.
3. Build it in [`places.py`](../clubcms/apps/core/backups/places.py), and in `sources.py` for the command line.
4. Add it to the shared tests in `test_backup_destinations.py`.

A service with OAuth gets a callable that returns a fresh access token, and saves the new refresh token when the service changes it. Its settings page needs a view for the answer of the service. Restoring on a new server has to work without the panel, so the command needs a way to log in too.
