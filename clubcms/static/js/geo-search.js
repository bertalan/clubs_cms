/**
 * The search page: "Near me" and the results per page.
 *
 * With a position every search is a POST of #geo-form, also from the links to the filters
 * and to the other pages: the position must not end up in an address. Without a position
 * the form and the links are a GET, so that they can be shared.
 */
(function () {
  'use strict';

  var form       = document.getElementById('search-form');
  var locateBtn  = document.getElementById('geo-locate-btn');
  var clearBtn   = document.getElementById('geo-clear-btn');
  var controls   = document.getElementById('geo-controls');
  var status     = document.getElementById('geo-status');
  var geoForm    = document.getElementById('geo-form');
  var perPage    = document.getElementById('per-page-select');

  if (!form || !locateBtn) return;

  var fields = geoForm.elements;

  function isNear() {
    return fields.lat.value !== '' && fields.lng.value !== '';
  }

  // Every change starts again from the first page, except the link to another page
  function searchNear(changes) {
    changes = Object.assign({ q: form.elements.q.value, page: '' }, changes);
    Object.keys(changes).forEach(function (name) {
      if (fields[name]) fields[name].value = changes[name];
    });
    geoForm.submit();
  }

  form.addEventListener('submit', function (event) {
    if (!isNear()) return;
    event.preventDefault();
    searchNear({});
  });

  document.querySelectorAll('.page-search a[href^="?"]').forEach(function (link) {
    link.addEventListener('click', function (event) {
      // In a new tab the link opens the same search without the position
      if (!isNear() || event.ctrlKey || event.metaKey || event.shiftKey) return;
      event.preventDefault();
      searchNear(Object.fromEntries(new URL(link.href).searchParams));
    });
  });

  if (perPage) {
    perPage.addEventListener('change', function () {
      if (isNear()) {
        searchNear({ per_page: perPage.value });
        return;
      }
      var url = new URL(window.location.href);
      url.searchParams.set('per_page', perPage.value);
      url.searchParams.delete('page');
      window.location.href = url.toString();
    });
  }

  // The messages are translated in the template (data-msg-*). The symbol is
  // hidden from screen readers.
  function showStatus(symbol, text) {
    var icon = document.createElement('span');
    icon.setAttribute('aria-hidden', 'true');
    icon.textContent = symbol + ' ';
    status.replaceChildren(icon, text);
  }

  // ── "Near me" button click ──────────────────────────────────────
  locateBtn.addEventListener('click', function () {
    if (!navigator.geolocation) {
      showStatus('⚠', status.dataset.msgUnsupported);
      return;
    }

    showStatus('⏳', status.dataset.msgDetecting);
    locateBtn.disabled = true;

    navigator.geolocation.getCurrentPosition(
      function onSuccess(pos) {
        fields.lat.value = pos.coords.latitude.toFixed(6);
        fields.lng.value = pos.coords.longitude.toFixed(6);

        // Show controls
        controls.classList.remove('search-geo__controls--hidden');
        locateBtn.classList.add('search-geo__btn--active');

        searchNear({});
      },
      function onError(err) {
        locateBtn.disabled = false;
        if (err.code === err.PERMISSION_DENIED) {
          showStatus('⚠', status.dataset.msgDenied);
        } else {
          showStatus('⚠', status.dataset.msgFailed);
        }
      },
      { enableHighAccuracy: false, timeout: 10000, maximumAge: 300000 }
    );
  });

  // ── Clear location ──────────────────────────────────────────────
  if (clearBtn) {
    clearBtn.addEventListener('click', function () {
      fields.lat.value = '';
      fields.lng.value = '';
      controls.classList.add('search-geo__controls--hidden');
      locateBtn.classList.remove('search-geo__btn--active');
      status.textContent = '';
      form.submit();
    });
  }

  // ── The button next to the distances ────────────────────────────
  // To choose a distance sends nothing: with the arrow keys it would open a page at
  // each step. The button works also without this script, which only adds the text.
  geoForm.addEventListener('submit', function () {
    fields.q.value = form.elements.q.value;
  });
})();
