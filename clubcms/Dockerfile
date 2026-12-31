# Two images from one file: "dev" for docker-compose.yml and apple-container.sh,
# "prod" for docker-compose.prod.yml and for a build that names no target.
FROM python:3.12-slim AS base

ENV PYTHONDONTWRITEBYTECODE=1
ENV PYTHONUNBUFFERED=1

WORKDIR /app

# gettext: compilemessages. libpq5: the programs below. The Python packages bring their own
# libraries.
RUN apt-get update && apt-get install -y --no-install-recommends gettext libpq5 \
    && rm -rf /var/lib/apt/lists/*

# For the copies of the site and the way back. Same version as the server in the
# compose files: PostgreSQL 16 cannot load the copies of a newer pg_dump.
COPY --from=postgres:16-trixie \
    /usr/lib/postgresql/16/bin/pg_dump \
    /usr/lib/postgresql/16/bin/pg_restore \
    /usr/lib/postgresql/16/bin/psql \
    /usr/local/bin/

COPY requirements.txt requirements.lock ./
RUN pip install --no-cache-dir -r requirements.lock

EXPOSE 8000

ENTRYPOINT ["/app/entrypoint.sh"]


FROM base AS dev

COPY requirements-dev.txt requirements-dev.lock ./
RUN pip install --no-cache-dir -r requirements-dev.lock

COPY . .


FROM base AS prod

COPY . .

# entrypoint.sh runs the site as this user. It writes only in these folders:
# uploads and collectstatic. The compiled translations come from the repository.
RUN useradd --uid 10001 --create-home app \
    && mkdir -p staticfiles media private_media \
    && chown -R app:app staticfiles media private_media
