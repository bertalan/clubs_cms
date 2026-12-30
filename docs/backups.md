# Backups of the site

The site makes copies of itself and can send them to a cloud storage. Superusers choose where and how often, in the admin, under Settings > Backups. The background worker makes the copies, so [it must run](operations.md#background-worker).

A new site makes one copy every week and keeps four, on its own disk. Those copies help after a mistake, and are lost with the server. For a real backup, send them outside.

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

## What the site checks

- Before a copy, that the disk has enough space.
- After a copy, the size and the checksum of what it sent, and that PostgreSQL can read the database. A copy counts only after this check.
- Every week, one copy again. On the disk it reads all the files. From the cloud it reads the database and a thirteenth of the files, so that everything is read in about three months.

The oldest copies are deleted only after a new one has passed the check. If a copy fails, the home page of the admin says so and the superusers get one email, then one more when the copies work again. The page also warns when no copy has arrived in time and when the worker is not running.

## Restore

A restore replaces the whole database and the files that differ. Files that only this server has stay where they are. The command shows what it would do, and acts only with `--apply`.

You need the code of the site, of the same version as the copy or a newer one. For a copy in the cloud you also need the recovery key and the key of the service. The command asks for the two secrets. A script can put them in `BACKUP_RECOVERY_KEY` and `BACKUP_S3_SECRET`.

### On the same server

Without Docker, stop gunicorn and the worker, then run the commands [as the user of the site](operations.md#once-after-the-update-to-django-614):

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

In place of `latest` you can write a name of the list. The database changes all at once or not at all. Before that, the command saves the site as it is, and at the end it prints how to go back. The last two of these copies stay, and `--from before-restore` shows them.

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

For a copy that you have in a folder, use `--from folder --path /path/to/site`. It is the folder that holds `copies/` and `files/`: on the old server, `backups/site` inside `PRIVATE_MEDIA_ROOT`.

### After a restore

- Everybody has to log in again.
- The automatic copies are off, so that a test on another computer does not write among the copies of the real site. On the real one, turn them on in the admin.
- The admin lists the copies made until that day. `backups list` shows the later ones too.
- Notifications that were waiting on that day, and are not older than [`NOTIFICATION_MAX_AGE_HOURS`](operations.md#settings), leave when the worker starts.
- With another `SECRET_KEY`, type the [keys of outside services](operations.md#keys-of-outside-services) again. Who uses an app for two-step verification needs a [reset](operations.md#when-somebody-cannot-get-in).

Try a restore on another machine from time to time.

## The format

A copy can be read without this project, by anyone who has the recovery key.

```text
copies/<date>-<number>/database.dump    pg_dump --format=custom
copies/<date>-<number>/manifest.json    written last: without it there is no copy
files/<2 characters>/<64 characters>    one for each different content
```

On the server the name of a file in `files/` is its SHA-256 checksum. In the cloud everything is inside a folder with the name of the recovery key, and the name of a file is the HMAC-SHA256 of the checksum, so that the service cannot recognise a known photo.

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
