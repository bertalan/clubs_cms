# Operations

How to configure, update, back up and check a ClubCMS site. For the first installation see [INSTALL.md](../INSTALL.md).

Commands start from the `clubcms/` folder. In production with Docker, a management command runs as `docker compose -f docker-compose.prod.yml exec web python manage.py <command>`.

## Settings

The site reads its settings from environment variables. [`.env.prod.example`](../clubcms/.env.prod.example) is the file to copy; keep the real `.env` out of Git and readable only by its owner.

| Variable | Meaning |
|---|---|
| `DJANGO_SETTINGS_MODULE` | `clubcms.settings.prod` in production |
| `SECRET_KEY` | Long random text that signs sessions and links. A new value logs everybody out |
| `ALLOWED_HOSTS` | Domains of the site, separated by commas. The first one is the main domain |
| `CSRF_TRUSTED_ORIGINS` | The same domains with `https://` |
| `DATABASE_URL` | `postgres://user:password@host:port/name`. It must start with `postgres://`, and the password cannot contain `@`, `:` or `/` |
| `EMAIL_HOST`, `EMAIL_PORT`, `EMAIL_USER`, `EMAIL_PASSWORD` | Mail server. The connection uses STARTTLS, on port 587 unless you change it |
| `DEFAULT_FROM_EMAIL` | Sender of every email. Always set it |
| `WAGTAILADMIN_BASE_URL` | Public address of the site, used for the links in emails |

These are optional:

| Variable | Meaning |
|---|---|
| `TRUSTED_PROXY_IPS` | Addresses of the web servers in front of the application, as the application sees them. Default: `127.0.0.1` and `::1` |
| `PRIVATE_MEDIA_ROOT` | Folder for the files without a public address. Default: `private_media/` next to `manage.py` |
| `FEDERATION_ENABLED` | `true` turns on the exchange of events with other clubs |
| `FEDERATION_OUR_CLUB_CODE`, `FEDERATION_OUR_CLUB_NAME` | Code and name that identify this club to its partners |
| `VAPID_PUBLIC_KEY`, `VAPID_PRIVATE_KEY`, `VAPID_ADMIN_EMAIL` | Keys and contact for browser push messages |

`docker-compose.prod.yml` also reads `POSTGRES_DB`, `POSTGRES_USER`, `POSTGRES_PASSWORD` and `DOMAIN` from `.env`, and sets `TRUSTED_PROXY_IPS` itself.

Theme, contacts and search engine options are in the admin, under Settings > Site Settings. Payment providers are under Settings > Payment settings.

[`prod.py`](../clubcms/clubcms/settings/prod.py) sends browsers an HSTS header for one year that covers all subdomains. Before the first start, check that every subdomain of the domain works over HTTPS.

## Update a site

With Docker, [`deploy/deploy.sh`](../clubcms/deploy/deploy.sh) does this from the server:

1. Back up the database. If the backup is not valid, stop before any change.
2. Pull the code. Only a fast-forward is accepted.
3. Build the image of the `web` service.
4. Run `migrate`, `collectstatic` and `compilemessages`.
5. Start the services with the new image.
6. Ask `/health/` for an answer. If it is not 200, stop all the services and exit with an error.

Try the script on a test machine before you use it on a real site. Two steps are left to you:

```bash
# The worker has its own image
docker compose -f docker-compose.prod.yml up -d --build qcluster
# Only when deploy/nginx.conf has changed
docker compose -f docker-compose.prod.yml restart nginx
```

Without Docker the order is the same: back up, pull, `pip install -r requirements.lock`, `migrate`, `createcachetable`, `collectstatic --noinput`, `configure_sites`, `compilemessages`, `check`, then restart gunicorn and the worker together. Changes to the web server file and to the systemd units need a manual copy, a syntax test and a reload.

What the commands are for:

- `migrate` updates the database and creates the periodic jobs of the worker. With Docker it also runs each time a container starts.
- `createcachetable` creates the cache table. The cache is in the database because all the processes must share it: it holds the counters of the rate limits.
- `collectstatic` copies CSS and JavaScript to `staticfiles/`. Restart the application afterwards, because it reads the list of files only once.
- `compilemessages` builds the `.mo` files from the translations.
- `configure_sites` writes the main domain in the database. Pass `--domain=` to choose another one.

## Background worker

`python manage.py qcluster` must always run next to the web process, with the same settings, code and media folders. It sends the newsletters and runs the periodic jobs:

| Job | Frequency |
|---|---|
| Newsletters with a date | 5 minutes |
| Deletion of the photo positions that their authors did not confirm | 1 day |
| Events and interest counts of partner clubs, if federation is on | 1 hour |

Superusers see the queue and the failed jobs in the admin, under Settings > Maintenance. Restart the worker after every update, because it keeps the old code in memory.

Pages with a publication or expiry date need one more job, which the worker does not run. Start `publish_scheduled` from cron, for example every hour.

## Backup and restore

[`deploy/backup.sh`](../clubcms/deploy/backup.sh) saves the database of the Docker installation in `backups/`, checks that the copy is complete and deletes copies older than 30 days. The deploy script calls it too. For a copy every night, add this line to cron:

```text
0 3 * * * cd /path/to/clubcms && ./deploy/backup.sh
```

If you changed `POSTGRES_USER` or `POSTGRES_DB` in `.env`, export them before you run the script.

For installations without Docker, `clubcms/deploy/` also has a monthly backup script with a systemd service and timer. It keeps the last three copies, apart from the ones made at each update.

A database copy holds personal data and the site settings: protect it like a password and keep one outside the server. It does not contain:

- uploaded images and documents (`media/`);
- private files (`PRIVATE_MEDIA_ROOT`);
- the `.env` file;
- the TLS certificates and the web server configuration.

Save the files of the Docker installation with:

```bash
mkdir -p backups
(umask 077; docker compose -f docker-compose.prod.yml exec -T web \
    tar czf - media private_media > backups/files_$(date +%Y%m%d).tar.gz)
```

`backup.sh` does not delete these archives. To restore, use the same version of the code as the backup or a newer one. This replaces the current database, so make a copy of it first:

```bash
docker compose -f docker-compose.prod.yml stop web qcluster
docker compose -f docker-compose.prod.yml exec -T db dropdb --force -U clubcms clubcms
docker compose -f docker-compose.prod.yml exec -T db createdb -U clubcms clubcms
gunzip -c backups/db_DATE.sql.gz | docker compose -f docker-compose.prod.yml \
    exec -T db psql -U clubcms -q -v ON_ERROR_STOP=1 clubcms
docker compose -f docker-compose.prod.yml up -d
docker compose -f docker-compose.prod.yml exec -T web tar xzf - < backups/files_DATE.tar.gz
```

Try a restore on another machine from time to time.

## Web server

Start from [`deploy/nginx.conf`](../clubcms/deploy/nginx.conf). Any web server must:

- redirect HTTP to HTTPS and pass every request that is not a file to gunicorn, which must not be reachable from outside;
- set `Host`, `X-Forwarded-Proto` and `X-Real-IP` itself, replacing the values sent by the visitor. `X-Real-IP` counts only if the address of the web server is in `TRUSTED_PROXY_IPS`;
- serve `/static/` from `staticfiles/` and `/media/` from `media/`, with the headers of the example. In production Django does not serve `/media/`;
- accept requests of 20 MB, as in the example. One photo can be 10 MB.

`PRIVATE_MEDIA_ROOT` must be outside `media/` and outside every folder the web server reads. Only the application and the worker need access to it. If you change the path on a running site, move the files first.

## Useful commands

| Command | Use |
|---|---|
| `check --deploy` | Check the production settings |
| `publish_scheduled` | Publish and expire pages at their date |
| `sync_federation --dry-run` | List the partner clubs that a sync would contact |
| `clearsessions` | Delete expired sessions |
| `update_index` | Rebuild the search index |
| `rebuild_references_index` | Rebuild the list of where images and documents are used |
| `clean_photo_uploads` | Make the older photos of members follow the [current rules](features/contributions.md#photos). Lists only, unless you add `--apply` |
| `fixtree` | Repair the page tree |
| `build_demo_db`, `load_demo` | Demo content, never on a real site: see [INSTALL.md](../INSTALL.md#demo-content) |

## Tests

[`scripts/ci.sh`](../clubcms/scripts/ci.sh) runs the same checks on your computer and on GitHub Actions: deploy script syntax, Ruff, Django checks for development and production, missing migrations, translation files, links in the documentation, and all the tests. It uses the running development containers, or starts them and stops them at the end.

```bash
bash scripts/ci.sh
docker compose exec web pytest apps/events/ -q --tb=short    # one app
```

## Dependencies

`requirements.txt` has the accepted ranges, the same as `pyproject.toml`. `requirements.lock` has the exact versions, and it is the file every installation uses. To update:

1. Change the range in both files, if needed.
2. Run `bash scripts/lock.sh`. It needs Docker Compose and writes a new `requirements.lock`.
3. Rebuild with `docker compose up -d --build` and run `scripts/ci.sh`.
4. Commit the files together.
