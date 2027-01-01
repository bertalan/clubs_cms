/**
 * Aid Map — map of the helpers, opened with a click, and search of the place around it.
 *
 * Reads data from the helpers API endpoint and renders two shapes: a pin for who shares
 * the exact position, a wide circle for who shares only an area. The form is sent with
 * POST: a place in the address of the page would end up in the logs of the web server.
 *
 * Needs address-search.js.
 */
(function () {
  'use strict';

  // Without anybody to draw the page has no map, only the search.
  var mapContainer = document.getElementById('aid-map');

  /**
   * Parse a coordinate string that might use comma as decimal separator
   * (Italian/European locale).  "45,6395418" → 45.6395418
   */
  function parseCoord(s) {
    if (!s) return null;
    var v = s.trim().replace(',', '.');
    var n = parseFloat(v);
    return isNaN(n) ? null : n;
  }

  var texts = mapContainer ? mapContainer.dataset : {};
  var apiUrl = texts.apiUrl;
  var searchLat = parseCoord(texts.searchLat);
  var searchLng = parseCoord(texts.searchLng);
  var searchRadius = parseInt(texts.searchRadius, 10) || 50;

  // Form elements
  var form = document.getElementById('aid-search-form');
  var locationInput = document.getElementById('aid-search-location');
  var latInput = document.getElementById('aid-search-lat');
  var lngInput = document.getElementById('aid-search-lng');
  var locateBtn = document.getElementById('aid-locate-btn');
  var statusEl = document.getElementById('aid-search-status');
  var suggestionsEl = document.getElementById('aid-search-suggestions');
  var radiusSelect = document.getElementById('aid-search-radius');

  // Normalize existing hidden field values (fix comma-as-decimal from URL)
  if (latInput && latInput.value) latInput.value = latInput.value.replace(',', '.');
  if (lngInput && lngInput.value) lngInput.value = lngInput.value.replace(',', '.');

  // ── Map: it waits for a click, see on-click.js ──────────────
  if (mapContainer) mapContainer.addEventListener('map:ready', function (event) {
    var defaultCenter = [44.5, 11.0]; // Italy center
    var defaultZoom = 6;
    var center = (searchLat && searchLng) ? [searchLat, searchLng] : defaultCenter;
    var zoom = (searchLat && searchLng) ? 10 : defaultZoom;

    var map = L.map(event.target, { center: center, zoom: zoom, scrollWheelZoom: true });
    event.detail.tiles.addTo(map);

    var markersGroup = L.featureGroup().addTo(map);
    var pins = [];
    var areas = [];

    // Search radius circle
    var startMarker = null;
    if (searchLat && searchLng) {
      var searched = L.circle([searchLat, searchLng], {
        radius: searchRadius * 1000,
        color: 'var(--color-primary, #1a73e8)',
        fillColor: 'var(--color-primary, #1a73e8)',
        fillOpacity: 0.08,
        weight: 1,
        dashArray: '6 4',
      }).addTo(map);
      // Who answers from the edge of the circle is in the frame too
      map.fitBounds(searched.getBounds());

      // User position marker
      startMarker = L.circleMarker([searchLat, searchLng], {
        radius: 8,
        color: '#e53935',
        fillColor: '#e53935',
        fillOpacity: 0.9,
        weight: 2,
      }).addTo(map).bindPopup('<b>' + escapeHtml(locationInput && locationInput.value || texts.msgPosition) + '</b>', popupRoom());
    }

    // Clear of the zoom buttons, in a small map too
    function popupRoom() {
      return {
        autoPanPaddingTopLeft: [54, 8],
        maxWidth: Math.min(300, map.getSize().x - 110),
        maxHeight: Math.min(260, map.getSize().y - 70),
      };
    }

    // ── Load helpers from API ───────────────────────────────────
    function loadHelpers() {
      var body = new URLSearchParams({ radius: searchRadius });
      if (searchLat && searchLng) {
        body.set('lat', searchLat);
        body.set('lng', searchLng);
      }
      body.set('csrfmiddlewaretoken', form.elements.csrfmiddlewaretoken.value);

      fetch(apiUrl, { method: 'POST', body: body })
        .then(function (r) {
          // An expired form or session answers with a page
          if (!r.ok) throw new Error('HTTP ' + r.status);
          return r.json();
        })
        .then(function (data) {
          renderShapes(data.helpers || []);

          // Fit bounds if we have shapes and no geo search
          if (!searchLat && !searchLng && markersGroup.getLayers().length > 0) {
            map.fitBounds(markersGroup.getBounds().pad(0.1));
          }
          keepAreasWide();
          map.on('zoomend', keepAreasWide);
        })
        .catch(function (err) {
          console.error('Failed to load helpers:', err);
          statusEl.textContent = texts.msgFailed;
        });
    }

    // ── Shapes ──────────────────────────────────────────────────
    var COLOR = '#1565c0'; // the map is light in every theme
    var PIN_WIDTH = 25; // pixels, the image of Leaflet
    var AREA_MIN = 16; // pixels: from far away an area must not become a dot

    function renderShapes(helpers) {
      var byCentre = {};
      helpers.forEach(function (h) {
        if (h.area) {
          var key = h.area.centre.join();
          (byCentre[key] = byCentre[key] || []).push(h);
        } else if (h.lat != null && h.lon != null) {
          addShape(pins, L.marker([h.lat, h.lon], { alt: h.display_name }), [h]);
        }
      });
      Object.keys(byCentre).forEach(function (key) {
        var area = byCentre[key][0].area;
        var circle = L.circle(area.centre, {
          radius: area.error_km * 1000,
          color: COLOR,
          fillColor: COLOR,
          fillOpacity: 0.18,
          weight: 2,
        });
        addShape(areas, circle, byCentre[key]);
      });
      if (startMarker) startMarker.bringToFront();
    }

    // Shapes lie one over the other: a popup lists everybody drawn there, so nobody is hidden.
    function addShape(list, layer, helpers) {
      layer.helpers = helpers;
      layer.bindPopup(function () {
        var at = layer.getPopup().getLatLng(); // the point of a pin, or the click in a circle
        var around = areas.filter(function (circle) {
          return circle === layer || map.distance(at, circle.getLatLng()) <= circle.getRadius();
        });
        return popupOf(list === pins ? pinsNear(at) : [], around);
      }, popupRoom());
      list.push(layer);
      markersGroup.addLayer(layer);
    }

    function pinsNear(latLng) {
      var at = map.latLngToLayerPoint(latLng);
      return pins.filter(function (pin) {
        return at.distanceTo(map.latLngToLayerPoint(pin.getLatLng())) < PIN_WIDTH;
      });
    }

    function keepAreasWide() {
      areas.forEach(function (circle) {
        var real = circle.helpers[0].area.error_km * 1000;
        var centre = circle.getLatLng();
        var side = map.latLngToLayerPoint(centre).add([AREA_MIN, 0]);
        circle.setRadius(Math.max(real, map.distance(centre, map.layerPointToLatLng(side))));
      });
    }

    // ── Popups: names and notes are text, never HTML ────────────
    function popupOf(here, around) {
      var total = here.concat(around).reduce(function (sum, shape) { return sum + shape.helpers.length; }, 0);
      var popup = '<div class="aid-popup">';
      // The box scrolls: the number says that there is more below.
      if (total > 1) popup += '<p class="aid-popup__count">' + escapeHtml(texts.msgCount) + ': ' + total + '</p>';
      popup += listOf(here);
      if (around.length) popup += '<p class="aid-popup__area">' + escapeHtml(texts.msgArea) + '</p>' + listOf(around);
      return popup + '</div>';
    }

    function listOf(shapes) {
      if (!shapes.length) return '';
      var items = shapes.map(function (shape) { return shape.helpers.map(itemOf).join(''); });
      return '<ul class="aid-popup__list">' + items.join('') + '</ul>';
    }

    function itemOf(h) {
      var item = '<li class="aid-popup__helper">';
      item += '<b class="aid-popup__name">' + escapeHtml(h.display_name) + '</b>';
      item += '<div class="aid-popup__meta">' + escapeHtml(h.city || '');
      if (h.radius_km) item += ' &middot; ' + escapeHtml(texts.msgReach) + ': ' + h.radius_km + ' km';
      if (h.distance_km != null) item += ' &middot; <strong>' + h.distance_km + ' km</strong>';
      item += '</div>';
      if (h.notes) item += '<div class="aid-popup__notes">' + escapeHtml(h.notes.substring(0, 80)) + '</div>';
      item += '<div class="aid-popup__actions">';
      item += '<a href="helper/' + h.id + '/" class="aid-popup__link">' + escapeHtml(texts.msgDetails) + '</a>';
      item += '<a href="helper/' + h.id + '/contact/" class="aid-popup__link aid-popup__link--primary">' + escapeHtml(texts.msgRequest) + '</a>';
      return item + '</div></li>';
    }

    loadHelpers();
  });

  if (!form) return;

  // ── Search of a place ───────────────────────────────────────
  function goTo(lat, lng) {
    latInput.value = lat;
    lngInput.value = lng;
    form.submit();
  }

  var search = addressSearch.create({
    input: locationInput,
    list: suggestionsEl,
    status: statusEl,
    box: form,
    optionClass: 'aid-search__suggestion',
    onChoose: function (place) { goTo(place.lat, place.lng); },
  });

  form.addEventListener('submit', function (e) {
    var isNewPlace = !latInput.value || !lngInput.value;
    if (!isNewPlace || !locationInput.value.trim()) {
      addressSearch.forget(); // the form goes as it is
      return;
    }
    e.preventDefault();
    search();
  });

  // Another text is another place: the old position no longer counts
  locationInput.addEventListener('input', function () {
    latInput.value = '';
    lngInput.value = '';
  });

  radiusSelect.addEventListener('change', function () {
    if (latInput.value && lngInput.value) form.submit();
  });

  locateBtn.addEventListener('click', function () {
    addressSearch.locate(locateBtn, statusEl, function (lat, lng) {
      addressSearch.nameOf(lat, lng, statusEl, function (place) {
        locationInput.value = place ? place.city || place.label : '';
        goTo(lat.toFixed(6), lng.toFixed(6));
      });
    });
  });

  // ── Helpers ─────────────────────────────────────────────────
  function escapeHtml(str) {
    var div = document.createElement('div');
    div.textContent = str;
    return div.innerHTML;
  }
})();
