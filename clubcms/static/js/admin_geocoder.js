/**
 * Admin Geocoder Bridge — Injects geocoder-widget into Wagtail admin
 * for EventDetailPage location fields.
 *
 * Detects the "Location" tab, hides the raw coordinates field,
 * and inserts a [data-geocoder-widget] container that the
 * geocoder-widget.js will initialise automatically.
 */
(function () {
  'use strict';

  /* Field IDs used by Wagtail for EventDetailPage */
  var ADDR_ID   = 'id_location_address';
  var COORDS_ID = 'id_location_coordinates';

  function init() {
    var addrField   = document.getElementById(ADDR_ID);
    var coordsField = document.getElementById(COORDS_ID);

    /* Only act on pages that have both fields (EventDetailPage) */
    if (!addrField || !coordsField) return;

    /* Parse existing coordinates for initial marker position */
    var initialLat = '';
    var initialLng = '';
    var val = (coordsField.value || '').trim();
    if (val && val.indexOf(',') !== -1) {
      var parts = val.split(',');
      var lat = parseFloat(parts[0]);
      var lng = parseFloat(parts[1]);
      if (!isNaN(lat) && !isNaN(lng)) {
        initialLat = lat;
        initialLng = lng;
      }
    }

    /* ── Build the geocoder container ─────────────────────────── */
    var widget = document.createElement('div');
    widget.setAttribute('data-geocoder-widget', '');
    widget.setAttribute('data-target-coordinates', '#' + COORDS_ID);
    widget.setAttribute('data-search-placeholder', 'Search address…');
    if (initialLat !== '' && initialLng !== '') {
      widget.setAttribute('data-initial-lat', String(initialLat));
      widget.setAttribute('data-initial-lng', String(initialLng));
    }

    /* Insert the widget after the address field's panel wrapper */
    var addrPanel = addrField.closest('[data-field-wrapper]')
                 || addrField.closest('.w-field');
    if (addrPanel && addrPanel.parentNode) {
      addrPanel.parentNode.insertBefore(widget, addrPanel.nextSibling);
    } else {
      /* Fallback: insert before the coordinates field */
      var coordsPanel = coordsField.closest('[data-field-wrapper]')
                     || coordsField.closest('.w-field');
      if (coordsPanel && coordsPanel.parentNode) {
        coordsPanel.parentNode.insertBefore(widget, coordsPanel);
      }
    }

    window._initGeocoderWidgets();
    var searchInput = widget.querySelector('.geocoder__search-input');

    /* The search starts from the address of the event, and gives it back */
    searchInput.value = addrField.value;
    searchInput.addEventListener('change', function () {
      if (searchInput.value) addrField.value = searchInput.value;
    });
    widget.addEventListener('geocoder:chosen', function (event) {
      addrField.value = event.detail.label;
    });
  }

  /* Wait for DOM + Wagtail tab system to be ready */
  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', init);
  } else {
    /* Small delay to let Wagtail render panels */
    setTimeout(init, 100);
  }
})();
