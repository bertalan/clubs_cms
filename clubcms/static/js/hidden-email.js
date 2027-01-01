/**
 * Email addresses that programs cannot collect (includes/hidden_email.html).
 *
 * The page has each address in base64, in data-email. It is decoded when a person points
 * at the link, reaches it with the keyboard or activates it. The first time the link shows
 * the address and the page stays where it is; after that it is a normal email link. A link
 * with a message ready opens the email program at once, and its text does not change.
 *
 * Without this script the link goes to the contact page.
 */
(function () {
  'use strict';

  function linkOf(event) {
    return event.target.closest ? event.target.closest('a[data-email]') : null;
  }

  function addressOf(link) {
    const bytes = Uint8Array.from(atob(link.dataset.email), (letter) => letter.charCodeAt(0));
    return new TextDecoder().decode(bytes);
  }

  // Before the click too: "copy the address" in the menu of the browser needs it.
  function prepare(link) {
    const { subject, body } = link.dataset;
    let target = `mailto:${encodeURIComponent(addressOf(link)).replace('%40', '@')}`;
    if (body) {
      const lines = body.replace(/\r?\n/g, '\r\n');
      target += `?subject=${encodeURIComponent(subject)}&body=${encodeURIComponent(lines)}`;
    }
    link.href = target;
  }

  function onApproach(event) {
    const link = linkOf(event);
    if (link) prepare(link);
  }

  document.addEventListener('pointerover', onApproach);
  document.addEventListener('focusin', onApproach);

  // A click is also Enter on the keyboard, a touch and the command of a screen reader.
  document.addEventListener('click', (event) => {
    const link = linkOf(event);
    if (!link) return;
    prepare(link);
    if (link.dataset.body) return;
    event.preventDefault();
    link.textContent = addressOf(link);
    link.removeAttribute('data-email');
  });
})();
