/**
 * Address search and position of the browser, for aid-map.js and geocoder-widget.js.
 *
 * The browser asks this site, which asks Nominatim: see apps/core/addresses.py. It asks
 * only after Enter or a button, never while somebody types: the service forbids it.
 *
 * Needs includes/address_search.html, which has the address and the texts, and a form of
 * the page with the CSRF token.
 */
window.addressSearch = (function () {
  'use strict';

  var source = document.getElementById('address-search').dataset;

  // The search or the position that somebody waits for: only the last one. It no longer
  // counts when they type, choose or move something, or its answer would overwrite that.
  var current = null;
  // One request at a time: the site refuses a second one in the meantime.
  var queue = Promise.resolve();

  function start(status, message) {
    forget();
    current = { status: status };
    status.textContent = message;
    return current;
  }

  /** What the page waits for no longer counts. */
  function forget() {
    if (current) current.status.textContent = '';
    current = null;
  }

  /** Writes the message of the answer, then calls `onPlaces`: only if it still counts. */
  function ask(status, fields, onPlaces) {
    var mine = start(status, source.msgSearching);
    mine.text = fields.q;
    queue = queue
      .then(function () { return mine === current ? send(fields) : null; })
      // Any error ends here: a rejected queue would stop every later search
      .catch(function () { return { places: [], message: source.msgFailed }; });
    queue.then(function (answer) {
      if (mine !== current) return;
      current = null;
      status.textContent = answer.message;
      onPlaces(answer.places);
    });
  }

  /** {places, message}. The message is in the language of the page. */
  function send(fields) {
    var body = new URLSearchParams(fields);
    body.set('language', document.documentElement.lang);
    body.set('csrfmiddlewaretoken', document.querySelector('[name=csrfmiddlewaretoken]').value);
    // Not AbortSignal.timeout(): Safari has it only since version 16
    var limit = new AbortController();
    setTimeout(function () { limit.abort(); }, 15000);
    return fetch(source.url, { method: 'POST', body: body, signal: limit.signal })
      .then(function (response) {
        // An expired form answers with a page. The search itself always answers in JSON.
        var isPage = !/json/.test(response.headers.get('Content-Type'));
        if (response.status === 403 && isPage) return { places: [], message: source.msgExpired };
        return response.json();
      });
  }

  /** Calls `onPlace` with the place at a position, or with nothing: it may have no name. */
  function nameOf(lat, lng, status, onPlace) {
    ask(status, { lat: lat, lng: lng }, function (places) { onPlace(places[0]); });
  }

  /**
   * Returns the function that searches the text of `input`. A single place is chosen at
   * once, more of them go in `list`. `status` must be a live region.
   */
  function create(options) {
    var input = options.input;
    var list = options.list;
    var status = options.status;

    function close() { list.hidden = true; }

    function choose(place) {
      forget();
      close();
      input.value = place.label;
      options.onChoose(place);
    }

    function show(place) {
      var option = document.createElement('li');
      option.className = options.optionClass;
      option.setAttribute('role', 'option');
      option.tabIndex = 0;
      option.textContent = place.label;
      option.addEventListener('click', function () { choose(place); });
      option.addEventListener('keydown', function (event) {
        if (event.key === 'Enter') { choose(place); input.focus(); }
        else if (event.key === 'ArrowDown') (option.nextElementSibling || option).focus();
        else if (event.key === 'ArrowUp') (option.previousElementSibling || input).focus();
        else if (event.key === 'Escape') { close(); input.focus(); }
        else return;
        event.preventDefault();
      });
      list.appendChild(option);
    }

    input.addEventListener('input', function () {
      forget();
      status.textContent = '';
      close();
    });
    input.addEventListener('keydown', function (event) {
      if (event.key === 'Escape') close();
      if (event.key === 'ArrowDown' && !list.hidden) {
        event.preventDefault();
        list.firstElementChild.focus();
      }
    });
    document.addEventListener('click', function (event) {
      if (!options.box.contains(event.target)) close();
    });

    return function search() {
      var text = input.value.trim();
      if (current && current.text === text) return;
      close();
      ask(status, { q: text }, function (places) {
        if (places.length === 1) {
          choose(places[0]);
          return;
        }
        list.replaceChildren();
        places.forEach(show);
        list.hidden = !places.length;
      });
    };
  }

  /** Calls `onFound(lat, lng)`, or writes in `status` why there is no position. */
  function locate(button, status, onFound) {
    var mine = start(status, source.msgDetecting);
    if (!navigator.geolocation) {
      status.textContent = source.msgUnsupported;
      current = null;
      return;
    }
    button.disabled = true;
    navigator.geolocation.getCurrentPosition(
      function (position) {
        button.disabled = false;
        if (mine !== current) return;
        forget();
        onFound(position.coords.latitude, position.coords.longitude);
      },
      function (error) {
        button.disabled = false;
        if (mine !== current) return;
        current = null;
        status.textContent = error.code === error.PERMISSION_DENIED
          ? source.msgDenied
          : source.msgUndetected;
      },
      { enableHighAccuracy: true, timeout: 10000, maximumAge: 60000 }
    );
  }

  return { create: create, forget: forget, locate: locate, nameOf: nameOf };
})();
