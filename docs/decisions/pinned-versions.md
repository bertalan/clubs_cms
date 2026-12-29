# Package versions are pinned

Status: accepted.

## Context

The project depends on Django, Wagtail and many smaller packages. If each installation
resolves the versions by itself, two copies of the site can differ on the same day.

## Decision

[`requirements.txt`](../../clubcms/requirements.txt) states the accepted ranges.
[`requirements.lock`](../../clubcms/requirements.lock) states the exact version of every
package. Development, CI and production install the lock file.

## Consequences

- To add or update a package, change the range in `requirements.txt` and in
  `pyproject.toml`, then regenerate the lock file and rebuild the image:

  ```bash
  bash clubcms/scripts/lock.sh wagtail    # the packages to update
  docker compose -f clubcms/docker-compose.yml up -d --build
  bash clubcms/scripts/ci.sh
  ```

- Never edit the lock file by hand.
- A security update arrives only when someone regenerates the lock file.
