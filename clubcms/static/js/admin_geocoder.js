/**
 * Puts the address search and the map of geocoder-widget.js in two forms of the admin:
 * an event, which has one field for the coordinates, and a place, which has two.
 */
(function () {
  'use strict';

  function field(id) {
    return document.getElementById(id);
  }

  function init() {
    var address = field('id_location_address');
    var coordinates = field('id_location_coordinates');
    if (address && coordinates) return forAnEvent(address, coordinates);

    var place = {
      latitude: field('id_latitude'),
      longitude: field('id_longitude'),
      address: field('id_address'),
      city: field('id_city'),
    };
    if (place.latitude && place.longitude && place.address && place.city) forAPlace(place);
  }

  function forAnEvent(address, coordinates) {
    var numbers = (coordinates.value || '').split(',');
    var widget = create({ targetCoordinates: '#' + coordinates.id }, numbers[0], numbers[1]);
    var panel = panelOf(address);
    panel.parentNode.insertBefore(widget, panel.nextSibling);
    window._initGeocoderWidgets();

    /* The search starts from the address of the event, and gives it back */
    var search = widget.querySelector('.geocoder__search-input');
    search.value = address.value;
    search.addEventListener('change', function () {
      if (search.value) address.value = search.value;
    });
    address.addEventListener('input', window.addressSearch.forget);
    widget.addEventListener('geocoder:chosen', function (event) {
      address.value = event.detail.label;
    });
  }

  function forAPlace(place) {
    var targets = {
      targetLatitude: '#' + place.latitude.id,
      targetLongitude: '#' + place.longitude.id,
    };
    var widget = create(targets, place.latitude.value, place.longitude.value);
    /* Above the label of the first number */
    var panel = place.latitude.closest('.w-panel__wrapper') || panelOf(place.latitude);
    panel.parentNode.insertBefore(widget, panel);
    window._initGeocoderWidgets();

    /* The search follows the address and the town. A place found has one line for everything,
       and here each part has a field of its own: it gives back only a town that is missing. */
    var search = widget.querySelector('.geocoder__search-input');
    function follow() {
      window.addressSearch.forget();
      search.value = [place.address.value, place.city.value].filter(Boolean).join(', ');
    }
    follow();
    place.address.addEventListener('input', follow);
    place.city.addEventListener('input', follow);
    widget.addEventListener('geocoder:chosen', function (event) {
      if (!place.city.value) place.city.value = event.detail.city;
    });
  }

  function create(targets, latitude, longitude) {
    var widget = document.createElement('div');
    widget.setAttribute('data-geocoder-widget', '');
    Object.assign(widget.dataset, targets);
    latitude = parseFloat(latitude);
    longitude = parseFloat(longitude);
    if (!isNaN(latitude) && !isNaN(longitude)) {
      widget.dataset.initialLat = latitude;
      widget.dataset.initialLng = longitude;
    }
    return widget;
  }

  function panelOf(input) {
    return input.closest('[data-field-wrapper]') || input.closest('.w-field');
  }

  /* Wait for DOM + Wagtail tab system to be ready */
  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', init);
  } else {
    /* Small delay to let Wagtail render panels */
    setTimeout(init, 100);
  }
})();
