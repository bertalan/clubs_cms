/**
 * The large preview of a photo: albums (website/pages/gallery_page.html) and gallery
 * blocks (website/blocks/gallery_block.html).
 *
 * The page loads it as a module, so it runs once also with more than one gallery.
 * Without it each thumbnail is a link to the large image. The browser's own <dialog>
 * keeps the focus inside, closes with Esc and covers the page in every theme.
 */

function addElement(parent, tag, className) {
  const element = document.createElement(tag);
  element.className = className;
  return parent.appendChild(element);
}

function open(link) {
  const labels = link.closest('[data-lightbox]').dataset;
  const caption = link.dataset.lightboxCaption;

  const dialog = addElement(document.body, 'dialog', 'lightbox');
  dialog.setAttribute('aria-label', caption || labels.previewLabel);

  const close = addElement(dialog, 'button', 'lightbox__close');
  close.type = 'button';
  close.setAttribute('aria-label', labels.closeLabel);
  close.textContent = '\u00d7';

  const image = addElement(dialog, 'img', 'lightbox__image');
  image.src = link.dataset.lightboxSrc;
  image.alt = caption || labels.previewLabel;

  // Members write the caption: it goes in as text, never as HTML.
  if (caption) addElement(dialog, 'p', 'lightbox__caption').textContent = caption;

  // The button, or anywhere outside the photo and its caption.
  dialog.addEventListener('click', (event) => {
    if (event.target === dialog || event.target === close) dialog.close();
  });
  dialog.addEventListener('close', () => {
    dialog.remove();
    link.focus();
  });
  dialog.showModal();
}

document.querySelectorAll('[data-lightbox] [data-lightbox-src]').forEach((link) => {
  link.setAttribute('aria-haspopup', 'dialog');
  link.addEventListener('click', (event) => {
    // With these keys the person asks for a new tab or a download.
    if (event.ctrlKey || event.metaKey || event.shiftKey || event.altKey) return;
    event.preventDefault();
    open(link);
  });
});
