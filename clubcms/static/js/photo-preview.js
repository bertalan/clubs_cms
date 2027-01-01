/**
 * The window that shows the photos of a gallery one after the other: albums, gallery
 * blocks, places. It reads templates/includes/photo.html and lightbox_labels.html.
 *
 * The page loads it as a module, so it runs once also with more than one gallery.
 * Without it each thumbnail is a link to the large photo. The browser's own <dialog>
 * keeps the focus inside, closes with Esc and covers the page in every theme.
 */

const SWIPE = 50; // pixels
const PATIENCE = 20000; // milliseconds, for a page of an album
const AGAIN = [5000, 15000, 45000]; // milliseconds, before each new request of a thumbnail

const prepared = new Map(); // large photos, by address
const arriving = new Map(); // pages of an album, by address

let ui; // the window and its parts, made once
let grid; // the gallery that is open
let current; // the link of the photo on show
let finger = null; // where a swipe started
let calm = null; // takes away the button of an animation, and stops it

function addElement(parent, tag, className, attributes = {}) {
  const element = document.createElement(tag);
  element.className = className;
  for (const [name, value] of Object.entries(attributes)) element.setAttribute(name, value);
  return parent.appendChild(element);
}

function build(labels) {
  const dialog = addElement(document.body, 'dialog', 'lightbox', {
    'aria-label': labels.previewLabel, 'aria-describedby': 'lightbox-status',
  });
  const button = (name, label) => {
    const element = addElement(dialog, 'button', `lightbox__${name}`, { type: 'button', 'aria-label': label });
    addElement(element, 'span', 'lightbox__icon', { 'aria-hidden': 'true' });
    return element;
  };
  ui = {
    dialog,
    close: button('close', labels.closeLabel),
    previous: button('previous', labels.previousLabel),
    stage: addElement(dialog, 'div', 'lightbox__stage'),
    next: button('next', labels.nextLabel),
    // A screen reader hears both from the status, once and in words.
    caption: addElement(dialog, 'p', 'lightbox__caption', { 'aria-hidden': 'true' }),
    counter: addElement(dialog, 'p', 'lightbox__counter', { 'aria-hidden': 'true' }),
    problem: addElement(dialog, 'p', 'lightbox__problem', { role: 'alert' }),
    status: addElement(dialog, 'p', 'sr-only', { id: 'lightbox-status', 'aria-live': 'polite' }),
  };

  ui.previous.addEventListener('click', () => step('previous'));
  ui.next.addEventListener('click', () => step('next'));
  // The button, or anywhere outside the photo, its caption and the other buttons.
  dialog.addEventListener('click', (event) => {
    if (event.target === dialog || event.target === ui.stage || ui.close.contains(event.target)) dialog.close();
  });
  dialog.addEventListener('keydown', (event) => {
    const side = { ArrowLeft: 'previous', ArrowRight: 'next' }[event.key];
    // With these keys the arrows belong to the browser: Alt and left is "back".
    if (!side || event.altKey || event.ctrlKey || event.metaKey || event.shiftKey) return;
    event.preventDefault();
    step(side);
  });
  dialog.addEventListener('close', () => {
    release();
    calm?.();
    ui.stage.replaceChildren();
    prepared.clear();
    current.focus({ preventScroll: true });
    current.scrollIntoView({ block: 'nearest', behavior: 'instant' });
    if (history.state?.lightbox) history.back(); // without the Back button: see addStep
  });
  window.addEventListener('popstate', (event) => {
    if (!event.state?.lightbox) dialog.close();
    // Later: the browser reads it after this event.
    setTimeout(() => { history.scrollRestoration = 'auto'; });
  });
  // The page never stops these gestures: zoom and the vertical one stay with the browser.
  dialog.addEventListener('touchstart', touch, { passive: true });
  dialog.addEventListener('touchmove', drag, { passive: true });
  dialog.addEventListener('touchend', swipe, { passive: true });
  dialog.addEventListener('touchcancel', release, { passive: true });
}

/** While the window is open the history has one step more, for the Back button to close it. */
function addStep() {
  if (history.state?.lightbox) return; // the page was reloaded there, or came back with Forward
  // The page is already at the last photo seen: Back must not move it to where it was.
  history.scrollRestoration = 'manual';
  history.pushState({ lightbox: true }, '');
  history.scrollRestoration = 'auto';
}

/* The photos: those of the page, then those of the other pages of the album. */

const photos = () => [...grid.querySelectorAll('[data-lightbox-src]')];
const beside = (side) => photos()[photos().indexOf(current) + (side === 'next' ? 1 : -1)];
const otherPage = (side) => grid.dataset[`${side}Page`];

function more(side) {
  const address = otherPage(side);
  if (!address) return Promise.resolve();
  if (!arriving.has(address)) {
    arriving.set(address, addPage(grid, side, address).finally(() => arriving.delete(address)));
  }
  return arriving.get(address);
}

async function addPage(gallery, side, address) {
  const answer = await fetch(address, { signal: AbortSignal.timeout?.(PATIENCE) });
  if (!answer.ok) throw new Error(`${answer.status} ${address}`);
  const page = new DOMParser().parseFromString(await answer.text(), 'text/html');
  const other = page.getElementById(gallery.id);
  if (!other) throw new Error(`No photos in ${address}`);

  // A photo added in the meantime moves the others: some can be in both pages.
  const known = new Set([...gallery.querySelectorAll('[data-photo]')].map((link) => link.dataset.photo));
  const items = [...other.children].filter((item) => {
    const link = item.querySelector('[data-photo]');
    return link && !known.has(link.dataset.photo);
  });
  adopt(items);
  if (side === 'next') {
    gallery.append(...items);
    gallery.dataset.total = other.dataset.total;
    // The page links go on from the last page that is here.
    const links = page.querySelector('.pagination');
    if (links) gallery.parentElement.querySelector('.pagination')?.replaceWith(links);
  } else {
    gallery.prepend(...items);
    gallery.dataset.start = other.dataset.start;
  }
  const further = other.dataset[`${side}Page`];
  if (further) gallery.dataset[`${side}Page`] = further;
  else delete gallery.dataset[`${side}Page`];
}

/* The window */

function prepare(link) {
  const address = link.dataset.lightboxSrc;
  if (!prepared.has(address)) {
    const image = new Image();
    image.className = 'lightbox__image';
    image.alt = link.querySelector('img').alt;
    image.addEventListener('error', () => prepared.delete(address)); // the next time it tries again
    image.src = address;
    prepared.set(address, image);
  }
  return prepared.get(address);
}

function describe() {
  const all = photos();
  const index = all.indexOf(current);
  const start = Number(grid.dataset.start || 1);
  const position = start + index;
  const last = start + all.length - 1;
  const total = otherPage('next') ? Math.max(Number(grid.dataset.total), last + 1) : last;
  const words = current.querySelector('img').alt;
  const place = grid.dataset.positionLabel.replace('{position}', position).replace('{total}', total);
  const status = total > 1 ? `${place}: ${words}` : words;

  ui.caption.textContent = current.dataset.lightboxCaption; // members write it: text, never HTML
  ui.counter.textContent = `${position} / ${total}`;
  if (ui.status.textContent !== status) ui.status.textContent = status;
  for (const part of [ui.previous, ui.next, ui.counter]) part.hidden = total === 1;
  // "disabled" would take the focus away from the button.
  ui.previous.setAttribute('aria-disabled', position === 1);
  ui.next.setAttribute('aria-disabled', position === total);
}

function show(link, side) {
  calm?.();
  current = link;
  ui.problem.textContent = '';
  ui.stage.removeAttribute('aria-busy');
  describe();
  forgetTheOthers();

  const image = prepare(link);
  const put = () => {
    if (current !== link || !ui.dialog.open) return;
    ui.stage.removeAttribute('aria-busy');
    if (image.naturalWidth) {
      ui.stage.replaceChildren(image);
      move(image, link);
    } else addElement(ui.stage, 'p', 'lightbox__missing', { role: 'alert' }).textContent = grid.dataset.missingLabel;
    prepareBeside('next', link);
    prepareBeside('previous', link);
  };
  if (image.complete && image.naturalWidth) {
    image.dataset.from = side || '';
    put();
    return;
  }
  // Never the photo before with the new caption: the thumbnail, until the large one is here.
  const thumbnail = link.querySelector('img');
  const sketch = document.createElement('img');
  sketch.className = 'lightbox__image lightbox__image--sketch';
  sketch.alt = thumbnail.alt;
  sketch.src = thumbnail.currentSrc || thumbnail.src;
  sketch.dataset.from = side || '';
  sketch.addEventListener('error', () => sketch.remove());
  delete image.dataset.from;
  ui.stage.setAttribute('aria-busy', 'true');
  ui.stage.replaceChildren(sketch);
  image.decode().then(put, put);
}

/** An animation moves here, with its button: see js/animation.js. */
async function move(image, link) {
  const template = link.parentElement.querySelector('template');
  if (!template) return;
  const button = document.importNode(template.content.querySelector('button'), true);
  const { animate } = await import(button.dataset.script);
  if (current !== link || !ui.dialog.open || calm) return;
  // The moving version is smaller than the large photo: it takes the same place.
  image.style.width = `${image.offsetWidth}px`;
  image.style.height = `${image.offsetHeight}px`;
  ui.stage.after(button);
  const stop = animate(image, button);
  calm = () => {
    calm = null;
    stop();
    image.style.width = image.style.height = '';
    // With the focus lost the arrow keys would not reach the window.
    if (document.activeElement === button) ui.close.focus();
    button.remove();
  };
}

/** The photo before and the one after, also when they are in another page of the album. */
async function prepareBeside(side, link) {
  if (!beside(side) && otherPage(side)) {
    try {
      await more(side);
    } catch {
      return; // the button tries again, and says it if it fails
    }
    if (current !== link || !ui.dialog.open) return;
    describe();
  }
  if (beside(side)) prepare(beside(side));
}

function forgetTheOthers() {
  const near = [beside('previous'), current, beside('next')].map((link) => link?.dataset.lightboxSrc);
  for (const address of prepared.keys()) if (!near.includes(address)) prepared.delete(address);
}

async function step(side) {
  const from = current;
  if (!beside(side) && otherPage(side)) {
    ui.problem.textContent = '';
    ui.stage.setAttribute('aria-busy', 'true');
    let failed = false;
    try {
      await more(side);
    } catch {
      failed = true;
    }
    if (current !== from || !ui.dialog.open) return;
    ui.stage.removeAttribute('aria-busy');
    if (failed) ui.problem.textContent = grid.dataset.errorLabel;
    else describe();
  }
  if (beside(side)) show(beside(side), side);
}

/* A finger that goes left or right. Two fingers, a zoomed page or a vertical gesture do nothing here. */

const still = matchMedia('(prefers-reduced-motion: reduce)');

function way(event) {
  const point = event.changedTouches[0];
  const across = point.clientX - finger.clientX;
  return { across, sideways: Math.abs(across) > 2 * Math.abs(point.clientY - finger.clientY) };
}

function touch(event) {
  release();
  const zoomed = window.visualViewport && window.visualViewport.scale > 1.01;
  const [{ clientX, clientY }] = event.touches;
  if (event.touches.length === 1 && !zoomed) finger = { clientX, clientY };
}

function drag(event) {
  if (event.touches.length > 1) release();
  if (!finger || ui.next.hidden || still.matches) return;
  const { across, sideways } = way(event);
  ui.stage.toggleAttribute('data-dragged', sideways);
  ui.stage.style.translate = sideways ? `${across}px` : '';
}

function swipe(event) {
  if (!finger) return;
  const { across, sideways } = way(event);
  release();
  if (sideways && Math.abs(across) >= SWIPE) step(across < 0 ? 'next' : 'previous');
}

function release() {
  finger = null;
  ui.stage.removeAttribute('data-dragged');
  ui.stage.style.translate = '';
}

/* The page */

/** What each photo needs, also those that arrive later. */
function adopt(items) {
  for (const item of items) {
    item.querySelector('[data-lightbox-src]')?.setAttribute('aria-haspopup', 'dialog');
    askAgain(item.querySelector('img'));
  }
}

/** A site can be busy for a minute: a thumbnail that did not arrive does not stay broken. */
function askAgain(image) {
  const waits = [...AGAIN];
  const later = () => {
    if (waits.length) setTimeout(() => { image.src = image.src; }, waits.shift());
  };
  image.addEventListener('error', later);
  if (image.complete && !image.naturalWidth) later(); // it failed before this script
}

document.querySelectorAll('[data-lightbox]').forEach((gallery) => {
  adopt([...gallery.children]);
  gallery.addEventListener('click', (event) => {
    const link = event.target.closest('[data-lightbox-src]');
    // With these keys the person asks for a new tab or a download.
    if (!link || event.ctrlKey || event.metaKey || event.shiftKey || event.altKey) return;
    event.preventDefault();
    grid = gallery;
    if (!ui) build(gallery.dataset);
    ui.dialog.showModal();
    addStep();
    show(link);
  });
});
