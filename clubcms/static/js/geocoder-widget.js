/**
 * Geocoder Widget — Assisted geocoding with Leaflet map picker.
 *
 * Provides:
 * - Address search, after Enter or its button (address-search.js)
 * - Interactive Leaflet map with draggable marker
 * - "Use my position" browser geolocation button
 * - Manual lat/lng input fields
 * - Auto-populates a hidden coordinates field and optional city field
 *
 * Usage:
 *   Attach to any element with [data-geocoder-widget]:
 *     <div data-geocoder-widget
 *          data-target-coordinates="#id_aid_coordinates"
 *          data-target-city="#id_aid_location_city"
 *          data-initial-lat="45.4642"
 *          data-initial-lng="9.1900">
 *     </div>
 *   A form with a field for each number has data-target-latitude and data-target-longitude
 *   instead of data-target-coordinates: then there is no second pair of fields.
 *
 *   Needs on-click.js, address-search.js and includes/geocoder_map.html, which has the
 *   box of the map and the texts. When somebody chooses a place, the element gets
 *   "geocoder:chosen" with it.
 */
(function () {
  'use strict';

  var DEFAULT_LAT = 45.4642;
  var DEFAULT_LNG = 9.1900;
  var DEFAULT_ZOOM = 6;
  var MARKER_ZOOM = 14;
  var box = document.getElementById('geocoder-map');
  var texts = box.dataset;
  var widgets = 0;

  document.querySelectorAll('[data-geocoder-widget]').forEach(initWidget);

  /* Allow dynamic re-initialization for admin bridge */
  window._initGeocoderWidgets = function () {
    document.querySelectorAll('[data-geocoder-widget]:not([data-geocoder-ready])').forEach(initWidget);
  };

  function initWidget(container) {
    container.setAttribute('data-geocoder-ready', '1');
    // Resolve target fields
    var coordsSelector = container.dataset.targetCoordinates;
    var citySelector = container.dataset.targetCity;
    var coordsInput = coordsSelector ? document.querySelector(coordsSelector) : null;
    var cityInput = citySelector ? document.querySelector(citySelector) : null;

    // Parse initial coordinates
    var initialLat = parseFloat(container.dataset.initialLat) || null;
    var initialLng = parseFloat(container.dataset.initialLng) || null;
    var hasInitial = initialLat !== null && initialLng !== null
                     && !isNaN(initialLat) && !isNaN(initialLng);

    // ── Build DOM ──────────────────────────────────────────────────
    container.innerHTML = '';
    container.classList.add('geocoder');

    // Search row
    var searchRow = el('div', 'geocoder__search-row');
    var searchInput = el('input', 'geocoder__search-input form-input');
    searchInput.type = 'text';
    searchInput.placeholder = texts.msgPlaceholder;
    searchInput.setAttribute('autocomplete', 'off');
    searchInput.setAttribute('aria-label', texts.msgAddress);

    var searchBtn = el('button', 'geocoder__locate-btn btn btn-secondary');
    searchBtn.type = 'button';
    searchBtn.textContent = texts.msgSearch;

    var locateBtn = el('button', 'geocoder__locate-btn btn btn-secondary');
    locateBtn.type = 'button';
    locateBtn.setAttribute('aria-label', texts.msgPosition);
    locateBtn.innerHTML = '<svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><circle cx="12" cy="12" r="3"/><path d="M12 2v4m0 12v4m10-10h-4M6 12H2"/></svg>';

    searchRow.appendChild(searchInput);
    searchRow.appendChild(searchBtn);
    searchRow.appendChild(locateBtn);
    container.appendChild(searchRow);

    // Before the list, which covers what comes after it
    var statusEl = el('div', 'geocoder__status');
    statusEl.setAttribute('aria-live', 'polite');
    container.appendChild(statusEl);

    // Places found
    var suggestions = el('ul', 'geocoder__suggestions');
    suggestions.setAttribute('role', 'listbox');
    suggestions.setAttribute('aria-label', texts.msgPlaces);
    suggestions.hidden = true;
    container.appendChild(suggestions);

    // Map container
    var mapDiv = el('div', 'geocoder__map');
    container.appendChild(mapDiv);

    // Coordinates by hand: the two fields of the form, or a row that opens
    var manualRow = el('div', 'geocoder__manual-row');
    var latField, lngField;
    if (container.dataset.targetLatitude) {
      latField = { input: document.querySelector(container.dataset.targetLatitude) };
      lngField = { input: document.querySelector(container.dataset.targetLongitude) };
    } else {
      manualRow.id = 'geocoder-manual-' + (++widgets);
      latField = createManualField('lat', texts.msgLatitude, initialLat);
      lngField = createManualField('lng', texts.msgLongitude, initialLng);
      manualRow.appendChild(latField.wrap);
      manualRow.appendChild(lngField.wrap);
      container.appendChild(manualRow);
      addManualToggle();
    }

    // ── Map: it waits for a click, see on-click.js ───────────────────
    var map = null;
    var marker = null;
    var position = hasInitial ? [initialLat, initialLng] : null;
    mapDiv.appendChild(box.content.cloneNode(true));
    mapDiv.addEventListener('map:ready', function (e) {
      map = L.map(e.target, {
        center: position || [DEFAULT_LAT, DEFAULT_LNG],
        zoom: position ? MARKER_ZOOM : DEFAULT_ZOOM,
        scrollWheelZoom: true,
      });
      e.detail.tiles.addTo(map);
      if (position) showMarker();
      // Map click → place marker
      map.on('click', function (click) {
        setPosition(click.latlng.lat, click.latlng.lng, true);
        nameThePosition(click.latlng.lat, click.latlng.lng);
      });
    });

    // ── Address search ─────────────────────────────────────────────
    var search = addressSearch.create({
      input: searchInput,
      list: suggestions,
      status: statusEl,
      box: container,
      optionClass: 'geocoder__suggestion',
      onChoose: function (place) {
        setPosition(place.lat, place.lng, true);
        setTown(place.city);
        container.dispatchEvent(new CustomEvent('geocoder:chosen', { detail: place }));
      },
    });
    searchBtn.addEventListener('click', search);
    searchInput.addEventListener('keydown', function (e) {
      if (e.key !== 'Enter') return;
      e.preventDefault(); // Enter must not save the form around the widget
      search();
    });

    // ── Browser geolocation ────────────────────────────────────────
    locateBtn.addEventListener('click', function () {
      addressSearch.locate(locateBtn, statusEl, function (lat, lng) {
        setPosition(lat, lng, true);
        nameThePosition(lat, lng);
      });
    });

    // ── Manual coordinate toggle ───────────────────────────────────
    function addManualToggle() {
      var manualToggle = el('button', 'geocoder__manual-toggle');
      manualToggle.type = 'button';
      manualToggle.textContent = texts.msgManual;
      manualToggle.setAttribute('aria-expanded', 'false');
      manualToggle.setAttribute('aria-controls', manualRow.id);
      container.insertBefore(manualToggle, manualRow);
      manualRow.hidden = true;
      manualToggle.addEventListener('click', function () {
        var isHidden = manualRow.hidden;
        manualRow.hidden = !isHidden;
        manualToggle.setAttribute('aria-expanded', String(isHidden));
        manualToggle.textContent = isHidden
          ? texts.msgHide
          : texts.msgManual;
      });
    }

    // Manual input → update map
    latField.input.addEventListener('change', applyManual);
    lngField.input.addEventListener('change', applyManual);
    var isTownOld = false;

    function applyManual() {
      var lat = parseFloat(latField.input.value);
      var lng = parseFloat(lngField.input.value);
      if (!isNaN(lat) && !isNaN(lng) && lat >= -90 && lat <= 90 && lng >= -180 && lng <= 180) {
        setPosition(lat, lng, true);
        isTownOld = true;
      }
    }

    // One search for the two numbers: when somebody leaves both, not after the first
    manualRow.addEventListener('focusout', function (e) {
      if (!isTownOld || manualRow.contains(e.relatedTarget)) return;
      isTownOld = false;
      nameThePosition(position[0], position[1]);
    });

    // What somebody writes by hand wins over an answer that is still to come
    [cityInput, coordsInput, latField.input, lngField.input].forEach(function (input) {
      if (input) input.addEventListener('input', addressSearch.forget);
    });

    // ── Core: set position ─────────────────────────────────────────
    function setPosition(lat, lng, panMap) {
      addressSearch.forget();
      lat = Math.round(lat * 1000000) / 1000000;
      lng = Math.round(lng * 1000000) / 1000000;

      position = [lat, lng];
      if (map) {
        showMarker();
        if (panMap) map.setView(position, Math.max(map.getZoom(), MARKER_ZOOM));
      }

      // Update manual fields
      latField.input.value = lat;
      lngField.input.value = lng;

      // Update hidden coordinates field
      if (coordsInput) {
        coordsInput.value = lat + ',' + lng;
      }
    }

    function showMarker() {
      if (marker) {
        marker.setLatLng(position);
      } else {
        marker = L.marker(position, { draggable: true }).addTo(map);
        bindMarkerDrag(marker);
      }
    }

    function bindMarkerDrag(m) {
      m.on('dragend', function () {
        var pos = m.getLatLng();
        setPosition(pos.lat, pos.lng, false);
        nameThePosition(pos.lat, pos.lng);
      });
    }

    // ── Name of a position ─────────────────────────────────────────
    function nameThePosition(lat, lng) {
      // Until the answer comes, the old town must not be saved with the new position
      if (cityInput) cityInput.value = '';
      addressSearch.nameOf(lat, lng, statusEl, function (place) {
        setTown(place ? place.city : '');
        if (place && place.city) searchInput.value = place.label;
      });
    }

    /** The town of a new position. Without one the field stays, and the person reads it. */
    function setTown(town) {
      if (!cityInput) return;
      if (town) cityInput.value = town;
      else statusEl.textContent = texts.msgTown;
    }

    // ── Helpers ────────────────────────────────────────────────────
    function el(tag, cls) {
      var e = document.createElement(tag);
      if (cls) e.className = cls;
      return e;
    }

    function createManualField(name, label, initial) {
      var wrap = el('div', 'geocoder__manual-field');
      var lbl = el('label', 'form-label');
      lbl.textContent = label;
      var input = el('input', 'geocoder__coord-input form-input');
      input.type = 'number';
      input.step = 'any';
      input.name = '_geocoder_' + name;
      input.setAttribute('aria-label', label);
      if (initial !== null && !isNaN(initial)) input.value = initial;
      lbl.setAttribute('for', input.name);
      wrap.appendChild(lbl);
      wrap.appendChild(input);
      return { wrap: wrap, input: input };
    }
  }
})();
