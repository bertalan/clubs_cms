# Package versions are pinned

Status: accepted.

## Context

The project depends on Django, Wagtail and many smaller packages. If each installation
resolves the versions by itself, two copies of the site can differ on the same day.

## Decision

[`requirements.txt`](../../clubcms/requirements.txt) states the accepted ranges.
[`requirements.lock`](../../clubcms/requirements.lock) states the exact version of every
package, and every installation uses it. Development and CI add
[`requirements-dev.lock`](../../clubcms/requirements-dev.lock), made from
[`requirements-dev.txt`](../../clubcms/requirements-dev.txt): tests, lint and debugging
stay out of production.

## Consequences

- To add or update a package, change the range in `requirements.txt` or
  `requirements-dev.txt`, then regenerate the lock files and rebuild the image.
  `pyproject.toml` reads the same files:

  ```bash
  bash clubcms/scripts/lock.sh wagtail    # the packages to update
  docker compose -f clubcms/docker-compose.yml up -d --build
  bash clubcms/scripts/ci.sh
  ```

- Never edit a lock file by hand.
- A security update arrives only when someone regenerates the lock files.
