"""
The membership card as a PDF, in the size of a credit card.

- ``content``: what the card says, and nothing else about the member
- ``text``: the font, and texts that always fit their place
- ``logo``: the logo of the club, if it can be seen on white
- ``drawing``: the front and the back
- ``tagging``: the tags for screen readers, which ReportLab does not write by itself

See docs/features/membership.md.
"""

from .drawing import card_pdf

__all__ = ["card_pdf"]
