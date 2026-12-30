"""The map of a route reads its waypoints as JSON from the page."""

import html
import json
import re

from apps.website.blocks.route import RouteBlock


def test_waypoints_with_quotes_reach_the_map():
    waypoints = [
        {
            "name": 'Bar "da Gigi"',
            "coordinates": "45.5,9.25",
            "icon_type": "start",
            "notes": "L'ultimo <b>caffè</b>\nprima del passo \\o/",
        },
        {"name": "Stelvio", "coordinates": "46.5,10.4", "icon_type": "waypoint"},
    ]
    block = RouteBlock()

    content = block.render(block.to_python({"title": "Alps", "waypoints": waypoints}))

    data = re.search(r"data-waypoints=(['\"])(.*?)\1", content, re.S).group(2)
    assert json.loads(html.unescape(data)) == [waypoints[0], {**waypoints[1], "notes": ""}]
