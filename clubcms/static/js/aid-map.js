/**
 * Aid Map — map of the helpers, opened with a click, and search of the place around it.
 *
 * Reads data from the helpers API endpoint and renders markers. The form is sent with
 * POST: a place in the address of the page would end up in the logs of the web server.
 *
 * Needs address-search.js.
 */
(function () {
  'use strict';

  var mapContainer = document.getElementById('aid-map');
  if (!mapContainer) return;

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

  var texts = mapContainer.dataset;
  var apiUrl = mapContainer.dataset.apiUrl;
  var searchLat = parseCoord(mapContainer.dataset.searchLat);
  var searchLng = parseCoord(mapContainer.dataset.searchLng);
  var searchRadius = parseInt(mapContainer.dataset.searchRadius, 10) || 50;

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
  mapContainer.addEventListener('map:ready', function (event) {
    var defaultCenter = [44.5, 11.0]; // Italy center
    var defaultZoom = 6;
    var center = (searchLat && searchLng) ? [searchLat, searchLng] : defaultCenter;
    var zoom = (searchLat && searchLng) ? 10 : defaultZoom;

    var map = L.map(event.target, { center: center, zoom: zoom, scrollWheelZoom: true });
    event.detail.tiles.addTo(map);

    var markersGroup = L.featureGroup().addTo(map);

    // Search radius circle
    var searchCircle = null;
    if (searchLat && searchLng) {
      searchCircle = L.circle([searchLat, searchLng], {
        radius: searchRadius * 1000,
        color: 'var(--color-primary, #1a73e8)',
        fillColor: 'var(--color-primary, #1a73e8)',
        fillOpacity: 0.08,
        weight: 1,
        dashArray: '6 4',
      }).addTo(map);

      // User position marker
      L.circleMarker([searchLat, searchLng], {
        radius: 8,
        color: '#e53935',
        fillColor: '#e53935',
        fillOpacity: 0.9,
        weight: 2,
      }).addTo(map).bindPopup('<b>' + escapeHtml(locationInput && locationInput.value || texts.msgPosition) + '</b>');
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
          renderMarkers(data.helpers || []);

          // Fit bounds if we have markers and no geo search
          if (!searchLat && !searchLng && markersGroup.getLayers().length > 0) {
            map.fitBounds(markersGroup.getBounds().pad(0.1));
          }
        })
        .catch(function (err) {
          console.error('Failed to load helpers:', err);
          statusEl.textContent = texts.msgFailed;
        });
    }

    function renderMarkers(helpers) {
      var color = '#1565c0';

      helpers.forEach(function (h) {
        var lat = h.lat || h.latitude;
        var lon = h.lon || h.longitude;
        if (!lat || !lon) return;

        var marker = L.circleMarker([lat, lon], {
          radius: 7,
          color: color,
          fillColor: color,
          fillOpacity: 0.7,
          weight: 2,
        });

        var popup = '<div class="aid-popup">';
        popup += '<b class="aid-popup__name">' + escapeHtml(h.display_name) + '</b>';
        popup += '<div class="aid-popup__meta">' + escapeHtml(h.city || '');
        if (h.radius_km) popup += ' &middot; ' + h.radius_km + ' km';
        if (h.distance_km != null) popup += ' &middot; <strong>' + h.distance_km + ' km</strong>';
        popup += '</div>';
        if (h.notes) popup += '<div class="aid-popup__notes">' + escapeHtml(h.notes).substring(0, 80) + '</div>';
        popup += '<div class="aid-popup__actions">';
        if (h.id) {
          popup += '<a href="helper/' + h.id + '/" class="aid-popup__link">' + escapeHtml(texts.msgDetails) + '</a>';
          popup += '<a href="helper/' + h.id + '/contact/" class="aid-popup__link aid-popup__link--primary">' + escapeHtml(texts.msgRequest) + '</a>';
        }
        popup += '</div></div>';

        marker.bindPopup(popup);
        markersGroup.addLayer(marker);
      });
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
