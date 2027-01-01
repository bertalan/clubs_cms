"""
The box that opens on a pin of the map.

Leaflet brings a stylesheet of its own, with a white box and blue links, after those of the
theme: the words and the buttons that we put inside must stay readable.
"""

from apps.core.tests.css_page import Page
from apps.core.tests.test_theme_contrast import every_mode, every_state, every_theme, unreadable

# The close button lies over the box: here it is inside, to be read against its colour.
BOX = """<html><body><div class="{classes}" id="{id}"><div class="leaflet-popup">
  <div class="leaflet-popup-content-wrapper"><div class="leaflet-popup-content">{content}</div>
  <a class="leaflet-popup-close-button" href="#close"><span>×</span></a></div>
</div></div></body></html>"""
HELPER = """<div class="aid-popup">
  <p class="aid-popup__count">Available Helpers: 2</p>
  <p class="aid-popup__area">Approximate area, not the exact place.</p>
  <ul class="aid-popup__list"><li class="aid-popup__helper">
    <b class="aid-popup__name">Ada</b>
    <div class="aid-popup__meta">Bergamo <strong>3 km</strong></div>
    <div class="aid-popup__notes">Van with a ramp</div>
    <div class="aid-popup__actions">
      <a href="#" class="aid-popup__link">Details</a>
      <a href="#" class="aid-popup__link aid-popup__link--primary">Request Help</a>
    </div>
  </li></ul>
</div>"""
PLACE = '<strong>Garage</strong><br><a href="#">Details</a>'


class MapPage(Page):
    more_sheets = ("search.css", "../vendor/leaflet/leaflet.css")


@every_theme
@every_mode
@every_state
def test_the_box_of_a_pin_is_readable(slug, mode, state):
    for box, content in (("aid-map", HELPER), ("place-map", PLACE)):
        html = BOX.format(classes=f"{box} leaflet-container", id=box, content=content)

        assert unreadable(MapPage(slug, mode, html, state)) == ""
