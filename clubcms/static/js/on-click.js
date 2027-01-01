/**
 * Content of other sites, shown after a click (includes/on_click.html).
 *
 * A box with <template>: its content takes the place of the box. A button with a
 * group shows every <template data-on-click="group"> of the page.
 * A box with data-map: loads Leaflet from this site, then draws the points. If
 * data-map is empty, another script draws them when "map:ready" arrives.
 */
(function () {
  'use strict';

  const files = document.currentScript.dataset;
  const FOCUSABLE = 'a[href], button, iframe, video[controls]';
  let leaflet = null;

  document.addEventListener('click', (event) => {
    const button = event.target.closest('.on-click__button');
    if (!button) return;
    const box = button.closest('.on-click');
    const group = button.dataset.group;
    if (group) {
      showContent(box, document.querySelectorAll(`template[data-on-click="${CSS.escape(group)}"]`));
    } else if (box.hasAttribute('data-map')) {
      showMap(box);
    } else {
      showContent(box, box.querySelectorAll('template'));
    }
  });

  function showContent(box, templates) {
    const shown = [];
    templates.forEach((template) => {
      const content = document.importNode(template.content, true);
      shown.push(...content.children);
      (box.contains(template) ? box : template).before(content);
      template.remove();
    });
    box.remove();
    if (shown.length) focus(shown[0].matches(FOCUSABLE) ? shown[0] : shown[0].querySelector(FOCUSABLE) || shown[0]);
  }

  // The button is gone: without this, the keyboard starts again from the top.
  function focus(element) {
    if (!element.matches(FOCUSABLE) && !element.hasAttribute('tabindex')) element.tabIndex = -1;
    element.focus({ preventScroll: true });
  }

  function showMap(box) {
    loadLeaflet().then((L) => {
      if (!box.isConnected) return;
      const frame = document.createElement('div');
      frame.className = 'on-click__map';
      frame.setAttribute('role', 'region');
      frame.setAttribute('aria-label', box.dataset.label);
      box.replaceWith(frame);
      const tiles = L.tileLayer('https://tile.openstreetmap.org/{z}/{x}/{y}.png', {
        attribution: '&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a>',
        maxZoom: 19,
      });
      if (box.dataset.map) draw(L, frame, tiles, JSON.parse(box.dataset.map));
      else frame.dispatchEvent(new CustomEvent('map:ready', { bubbles: true, detail: { tiles } }));
      focus(frame);
    }).catch((error) => {
      leaflet = null;
      console.error('The map did not open:', error);
    });
  }

  function loadLeaflet() {
    leaflet ??= Promise.all([
      load('link', { rel: 'stylesheet', href: files.leafletCss }),
      load('script', { src: files.leafletJs }),
    ]).then(() => {
      const L = window.L;
      // On a live site the names of the files have a hash, which Leaflet cannot guess.
      L.Icon.Default.imagePath = '';
      L.Icon.Default.mergeOptions({
        iconUrl: files.marker,
        iconRetinaUrl: files.markerLarge,
        shadowUrl: files.markerShadow,
      });
      return L;
    });
    return leaflet;
  }

  function load(tag, attributes) {
    return new Promise((resolve, reject) => {
      const element = Object.assign(document.createElement(tag), attributes);
      element.onload = resolve;
      element.onerror = () => reject(new Error(`${attributes.href || attributes.src} is missing`));
      document.head.append(element);
    });
  }

  function draw(L, frame, tiles, data) {
    const map = L.map(frame);
    const places = data.points.map((point) => point.at);
    if (places.length > 1) map.fitBounds(places, { padding: [30, 30] });
    else map.setView(places[0], data.zoom);
    tiles.addTo(map);
    data.points.forEach((point) => {
      const marker = L.marker(point.at, { alt: point.title, ...pin(L, point) }).addTo(map);
      // Leaflet gives its name only to a pin that is an image.
      if (point.icon) marker.getElement().setAttribute('aria-label', point.title);
      if (!point.title) return;
      // Clear of the zoom buttons, in a small map too: as in aid-map.js
      marker.bindPopup(popup(point), {
        autoPanPaddingTopLeft: [54, 8],
        maxWidth: Math.min(300, map.getSize().x - 110),
      });
      if (point.directions) marker.openPopup();
    });
    if (data.line && places.length > 1) {
      L.polyline(places, { color: 'var(--color-primary, #0F172A)', weight: 3 }).addTo(map);
    }
  }

  // The usual pin, or the icon of a stop.
  function pin(L, point) {
    if (!point.icon) return {};
    const html = document.createElement('i');
    html.className = `fa-solid ${point.icon}`;
    return { icon: L.divIcon({ html, className: 'on-click__stop', iconSize: [32, 32], popupAnchor: [0, -14] }) };
  }

  // Names and addresses are text, never HTML.
  function popup(point) {
    const content = document.createElement('div');
    const title = document.createElement(point.url ? 'a' : 'strong');
    if (point.url) title.href = point.url;
    title.textContent = point.title;
    content.append(title);
    point.lines.forEach((line) => content.append(document.createElement('br'), line));
    if (point.directions) {
      const link = document.createElement('a');
      link.href = point.directions.url;
      link.target = '_blank';
      link.rel = 'noopener';
      link.style.cssText = 'color:#1a73e8;font-weight:600;';
      link.textContent = `${point.directions.text} →`;
      content.append(document.createElement('br'), link);
    }
    return content;
  }
})();
