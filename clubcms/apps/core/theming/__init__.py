"""
Themes as folders with a manifest.

- ``manifest``: reads ``theme.toml`` and refuses what the contract does not know
- ``tokens``: names, formats and derived values of the theme
- ``colour``: contrast of WCAG 2.2 and readable variants of a colour
- ``registry``: the themes installed on this server
- ``resolver``: the theme of a site, and its colours for pages, app and emails
- ``contract``: the checks of ``manage.py check_theme``

See docs/themes.md, and themes/README.md for the names in a manifest.
"""
