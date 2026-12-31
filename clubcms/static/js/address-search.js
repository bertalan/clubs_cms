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

  /** {places, message}. The message is in the language of the page. */
  function ask(fields) {
    var body = new URLSearchParams(fields);
    body.set('language', document.documentElement.lang);
    body.set('csrfmiddlewaretoken', document.querySelector('[name=csrfmiddlewaretoken]').value);
    return fetch(source.url, { method: 'POST', body: body })
      .then(function (response) { return response.json(); })
      .catch(function () { return { places: [], message: source.msgFailed }; });
  }

  /** The name of a position: a town, if the service knows it. */
  function nameOf(lat, lng) {
    return ask({ lat: lat, lng: lng }).then(function (answer) { return answer.places[0]; });
  }

  /**
   * Returns the function that searches the text of `input`. A single place is chosen at
   * once, more of them go in `list`. `status` must be a live region.
   */
  function create(options) {
    var input = options.input;
    var list = options.list;
    var status = options.status;
    var waitingFor = null;

    function close() { list.hidden = true; }

    function choose(place) {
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
      waitingFor = null; // an answer that arrives now is for another text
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
      if (text === waitingFor) return;
      waitingFor = text;
      close();
      status.textContent = source.msgSearching;
      ask({ q: text }).then(function (answer) {
        if (text !== waitingFor) return;
        waitingFor = null;
        status.textContent = answer.message;
        if (answer.places.length === 1) {
          choose(answer.places[0]);
          return;
        }
        list.replaceChildren();
        answer.places.forEach(show);
        list.hidden = !answer.places.length;
      });
    };
  }

  /** Calls `onFound(lat, lng)`, or writes in `status` why there is no position. */
  function locate(button, status, onFound) {
    if (!navigator.geolocation) {
      status.textContent = source.msgUnsupported;
      return;
    }
    status.textContent = source.msgDetecting;
    button.disabled = true;
    navigator.geolocation.getCurrentPosition(
      function (position) {
        button.disabled = false;
        status.textContent = '';
        onFound(position.coords.latitude, position.coords.longitude);
      },
      function (error) {
        button.disabled = false;
        status.textContent = error.code === error.PERMISSION_DENIED
          ? source.msgDenied
          : source.msgUndetected;
      },
      { enableHighAccuracy: true, timeout: 10000, maximumAge: 60000 }
    );
  }

  return { create: create, locate: locate, nameOf: nameOf };
})();
