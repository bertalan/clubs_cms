/**
 * The theme menu of the demo sites (includes/theme_menu.html).
 *
 * It changes the stylesheet in this browser only and remembers the choice. Pages
 * without the menu do not load this file, so an old choice has no effect there.
 */
(function () {
  'use strict';

  const STORAGE_KEY = 'clubcms_theme_preview';

  const select = document.getElementById('theme-switcher-select');
  const link = document.querySelector('link[href*="/css/themes/"]');
  if (!select || !link) return;

  // The storage can be blocked by the browser: the menu works without it.
  function remembered() {
    try { return window.localStorage.getItem(STORAGE_KEY); } catch (e) { return null; }
  }

  function remember(theme) {
    try { window.localStorage.setItem(STORAGE_KEY, theme); } catch (e) { /* not kept */ }
  }

  function show() {
    link.href = select.selectedOptions[0].dataset.stylesheet;
  }

  const saved = remembered();
  if (Array.from(select.options).some((option) => option.value === saved)) {
    select.value = saved;
    show();
  }

  select.addEventListener('change', function () {
    remember(this.value);
    show();
  });
})();
