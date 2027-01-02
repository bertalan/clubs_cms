# Installation

This is the only installation guide of ClubCMS. Settings, updates and backups are in [docs/operations.md](docs/operations.md).

## Requirements

- Git.
- Docker with Docker Compose 2. On a Mac, [Apple container](https://github.com/apple/container) with `jq` works too, for development only.

The containers provide Python 3.12, PostgreSQL 16 and every library.

```bash
git clone https://github.com/bertalan/clubs_cms.git
cd clubs_cms/clubcms
```

Every command below starts from the `clubcms/` folder.

## Development

```bash
bash scripts/dev.sh up
bash scripts/dev.sh manage createsuperuser
```

`up` builds the image, starts two services and waits until the site answers. Development needs no `.env` file.

| Service | Content |
|---|---|
| `web` | Django development server on port 8888, with the code mounted from the folder |
| `db` | PostgreSQL 16, reachable only from the other container |

At each start the web container applies the migrations and creates the cache table (see [`entrypoint.sh`](clubcms/entrypoint.sh)). If a setting is wrong, the database does not answer or a migration fails, the container stops and the log says why.

| Address | Page |
|---|---|
| <http://localhost:8888/en/> | Site in English. `/it/`, `/de/`, `/fr/` and `/es/` answer once they have pages |
| <http://localhost:8888/admin/> | Wagtail admin |
| <http://localhost:8888/django-admin/> | Django admin, only for superusers |
| <http://localhost:8888/en/account/login/> | Login for members |

Emails are not sent: they appear in the log, with the confirmation links for new accounts.

[`scripts/dev.sh`](clubcms/scripts/dev.sh) has these commands:

| Command | Action |
|---|---|
| `up` | Start the site. Run it again after a change to a lock file or to the `Dockerfile`: it builds the new image |
| `stop` | Stop the site and keep the data |
| `status` | Show the containers |
| `logs` | Follow the log of the site. Ctrl+C leaves it |
| `manage <args>` | Run `manage.py` |
| `exec <args>` | Run another command in the container of the site |
| `test [args]` | Run pytest in a temporary container with its own database |

The script works with Docker and with Apple container, and uses the one that is running. If both are running, it takes the one that already has the ClubCMS containers. If that does not decide, it takes Docker on Linux and Apple container on macOS. To choose yourself, set `DEV_ENGINE=docker` or `DEV_ENGINE=container`.

`up` reads `CLUBCMS_PORT`, for a port other than 8888. The `Makefile` has short names for the common commands.

### Native commands

You can also call the engine directly:

| Action | Docker | Apple container |
|---|---|---|
| Start | `docker compose up -d --build` | `bash scripts/apple-container.sh up` |
| Stop, keep the data | `docker compose stop` | `container stop clubcms-web clubcms-db` |
| Show the containers | `docker compose ps -a` | `container ls -a` |
| Log of the site | `docker compose logs -f web` | `container logs -f clubcms-web` |
| Log of the database | `docker compose logs -f db` | `container logs -f clubcms-db` |
| Run `manage.py` | `docker compose exec web python manage.py <args>` | `container exec -it clubcms-web python manage.py <args>` |
| Open a shell | `docker compose exec web bash` | `container exec -it clubcms-web bash` |
| Delete the containers, the database and the uploaded files | `docker compose down -v` | `container stop clubcms-web clubcms-db`<br>`container rm clubcms-web clubcms-db`<br>`container volume rm clubcms-pg16data clubcms-static clubcms-media` |

Apple container needs several commands to start the site, so there it is a script. `dev.sh` has no command that deletes data.

## Demo content

A new site is empty. The demo has pages, events, members and photos in English and Italian. Everything is in the repository: the load needs no other site.

```bash
bash scripts/dev.sh manage build_demo_db
bash scripts/dev.sh manage load_demo --lang en --primary --flush --apply
bash scripts/dev.sh manage load_demo --lang it --apply
```

`--primary` makes the language the main one of the site. `--flush` deletes pages, site settings, event registrations and other content before loading: never use it on a site with real data. Without `--apply` the command changes nothing: it lists what it would delete and load.

Demo members have no password, so nobody can log in as them. To give them one, set `DEMO_MEMBER_PASSWORD` for the first load:

```bash
bash scripts/dev.sh exec env DEMO_MEMBER_PASSWORD=<password> \
    python manage.py load_demo --lang en --primary --flush --apply
```

The [manual](clubcms/MANUAL.md#14-demo-data) lists what the demo creates.

## Production with Docker

Production needs Docker Compose: Apple `container` cannot read compose files.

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

5. Log in to `/admin/`. After the password the site asks for a second step, and the first time it opens the page to set it up: add an authenticator app or a passkey, and keep the ten recovery codes away from the phone. The admin stays closed until then. `STAFF_TWO_STEP` in `.env` decides who needs it and from which day: [docs/operations.md](docs/operations.md#two-step-verification).

6. Open Settings > Site Settings and enter name, theme and contacts. The [manual](clubcms/MANUAL.md) continues from here.

## Production without Docker

ClubCMS also runs on a server with Python 3.12, PostgreSQL 16 with its client programs, gettext and a web server such as nginx. The steps are the same as above, with these differences:

1. In `postgresql.conf` set `max_locks_per_transaction = 256` and restart PostgreSQL: with the default, 64, bringing back a [backup](docs/backups.md#when-the-command-refuses) can fail. The Docker files do it already.
2. Create a virtual environment and run `pip install -r requirements.lock`.
3. Set the variables of `.env.prod.example` in the environment of every process, with `DJANGO_SETTINGS_MODULE=clubcms.settings.prod`.
4. Run `migrate`, `createcachetable`, `collectstatic --noinput`, `configure_sites` and `createsuperuser` with `python manage.py`.
5. Keep two services running from the `clubcms/` folder: `gunicorn clubcms.wsgi:application` and `python manage.py qcluster`.
6. Configure the web server as described in [docs/operations.md](docs/operations.md#web-server).

`clubcms/deploy/` has a script, systemd units and an nginx file written for one site. Use them as an example: paths and names must change.

## After the installation

- Set up the backups: [docs/backups.md](docs/backups.md). Until then the site makes a copy every week on its own disk, which is lost with the server.
- Know that every Monday the site sends the names and the versions of its libraries to `api.osv.dev`, a public database, and writes to the superusers if one has a known vulnerability. The first email can arrive in the first week. How it works and how to turn it off: [docs/operations.md](docs/operations.md#known-vulnerabilities).
- Read how to update a site: [docs/operations.md](docs/operations.md#update-a-site).
