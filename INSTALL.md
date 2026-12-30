# Installation

This is the only installation guide of ClubCMS. Settings, updates and backups are in [docs/operations.md](docs/operations.md).

## Requirements

- Git.
- Docker with Docker Compose 2, or [Apple container](https://github.com/apple/container) on a Mac.

The containers provide Python 3.12, PostgreSQL 16 and every library.

```bash
git clone https://github.com/bertalan/clubs_cms.git
cd clubs_cms/clubcms
```

Every command below starts from the `clubcms/` folder.

## Development with Docker Compose

```bash
docker compose up -d
docker compose logs -f web     # wait for "Starting development server", then Ctrl+C
docker compose exec web python manage.py createsuperuser
```

`docker-compose.yml` sets all the variables, so development needs no `.env` file. It starts two services:

| Service | Content |
|---|---|
| `web` | Django development server on port 8888, with the code mounted from the folder |
| `db` | PostgreSQL 16, reachable only from the other container |

At each start the web container applies the migrations and creates the cache table (see [`entrypoint.sh`](clubcms/entrypoint.sh)).

| Address | Page |
|---|---|
| <http://localhost:8888/en/> | Site in English. `/it/`, `/de/`, `/fr/` and `/es/` answer once they have pages |
| <http://localhost:8888/admin/> | Wagtail admin |
| <http://localhost:8888/django-admin/> | Django admin |
| <http://localhost:8888/en/account/login/> | Login for members |

Emails are not sent: they appear in `docker compose logs web`, with the confirmation links for new accounts.

After a change to `requirements.lock` or to the `Dockerfile`, rebuild with `docker compose up -d --build`. `docker compose down` stops the containers and keeps the data; `docker compose down -v` deletes the database and the uploaded files too. The `Makefile` has short names for the common commands.

## Development with Apple container

[`scripts/apple-container.sh`](clubcms/scripts/apple-container.sh) starts the same two services without Docker. It needs `container` and `jq`.

```bash
bash scripts/apple-container.sh up
bash scripts/apple-container.sh manage createsuperuser
```

The other commands are `stop`, `status` and `logs`. `manage` runs any `manage.py` command: where this guide says `docker compose exec web python manage.py <command>`, use `bash scripts/apple-container.sh manage <command>`. Set `CLUBCMS_PORT` for a port other than 8888.

## Demo content

A new site is empty. The demo has pages, events, members and photos in English and Italian. The first load downloads the photos.

```bash
docker compose exec web python manage.py build_demo_db
docker compose exec web python manage.py load_demo --lang en --primary --flush --apply
docker compose exec web python manage.py load_demo --lang it
```

`--primary` makes the language the main one of the site. `--flush` deletes pages, site settings, event registrations and other content before loading: never use it on a site with real data. Without `--apply` it only lists what it would delete and load.

Demo members have no password, so nobody can log in as them. To give them one, set `DEMO_MEMBER_PASSWORD` for the first load:

```bash
docker compose exec -e DEMO_MEMBER_PASSWORD=<password> web \
    python manage.py load_demo --lang en --primary --flush --apply
```

The [manual](clubcms/MANUAL.md#14-demo-data) lists what the demo creates.

## Production with Docker

[`docker-compose.prod.yml`](clubcms/docker-compose.prod.yml) starts gunicorn, the background worker, PostgreSQL and nginx with HTTPS. No automated test starts these four services together: try them on a test machine before you use them for a real site.

1. Copy the example file and fill it in. The variables are explained in [docs/operations.md](docs/operations.md#settings).

   ```bash
   cp .env.prod.example .env
   chmod 600 .env
   ```

   The database password appears twice, in `POSTGRES_PASSWORD` and in `DATABASE_URL`. Use letters and digits only.

2. Put the TLS certificate in the `letsencrypt_data` volume before nginx starts for the first time. nginx reads `live/<DOMAIN>/fullchain.pem` and `live/<DOMAIN>/privkey.pem`, the layout of Let's Encrypt. For renewals it serves `/.well-known/acme-challenge/` from the `certbot_webroot` volume. The repository has no service that requests or renews certificates.

3. Prepare the database and the static files, then create the first administrator.

   ```bash
   docker compose -f docker-compose.prod.yml build
   docker compose -f docker-compose.prod.yml run --rm web python manage.py collectstatic --noinput
   docker compose -f docker-compose.prod.yml run --rm web python manage.py configure_sites
   docker compose -f docker-compose.prod.yml run --rm web python manage.py createsuperuser
   ```

   Each `run` applies the pending migrations first. `configure_sites` gives the site the first domain in `ALLOWED_HOSTS`.

4. Start the services and wait until `ps` shows `db` and `web` as healthy. The worker and nginx start after `web`.

   ```bash
   docker compose -f docker-compose.prod.yml up -d
   docker compose -f docker-compose.prod.yml ps
   ```

5. Log in to `/admin/`, open Settings > Site Settings and enter name, theme and contacts. The [manual](clubcms/MANUAL.md) continues from here.

## Production without Docker

ClubCMS also runs on a server with Python 3.12, PostgreSQL 16, gettext and a web server such as nginx. The steps are the same as above, with these differences:

1. Create a virtual environment and run `pip install -r requirements.lock`.
2. Set the variables of `.env.prod.example` in the environment of every process, with `DJANGO_SETTINGS_MODULE=clubcms.settings.prod`.
3. Run `migrate`, `createcachetable`, `collectstatic --noinput`, `configure_sites` and `createsuperuser` with `python manage.py`.
4. Keep two services running from the `clubcms/` folder: `gunicorn clubcms.wsgi:application` and `python manage.py qcluster`.
5. Configure the web server as described in [docs/operations.md](docs/operations.md#web-server).

`clubcms/deploy/` has a script, systemd units and an nginx file written for one site. Use them as an example: paths and names must change.

## After the installation

- Set up backups: [docs/operations.md](docs/operations.md#backup-and-restore).
- Read how to update a site: [docs/operations.md](docs/operations.md#update-a-site).
