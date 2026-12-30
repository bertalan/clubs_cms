# Security

## Report a vulnerability

Report it in private on GitHub:

1. Open the [Security tab](https://github.com/bertalan/clubs_cms/security) of the repository.
2. Click **Report a vulnerability** and fill in the form. You need a GitHub account.

Only the maintainers and you can read the report. Do not open an issue or a pull request about it: they are public, and sites that run ClubCMS would be exposed before a fix exists.

Say what an attacker could do, how to reproduce it, and which commit you tested. Test only on your own installation, never on the site of a club, and do not put personal data in the report.

## Supported versions

Only the latest commit on `main` gets security fixes. There are no older versions with fixes of their own.

## What to expect

- The maintainers answer in the report itself. ClubCMS is a small project, so there is no guaranteed time for an answer.
- If the problem is confirmed, the fix is prepared in private and then published on `main`, with a security advisory on GitHub.
- The advisory names you if you want.
- There are no rewards in money.

## If you run a site

Update as soon as a security fix comes out: [docs/operations.md](docs/operations.md) has the steps. The problems of a single site, such as a lost password or wrong personal data, go to the club that runs it.
