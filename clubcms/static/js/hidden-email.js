/**
 * Email addresses that programs cannot collect (includes/hidden_email.html).
 *
 * The page has each address in base64, in data-email. It is decoded when a person points
 * at the link, reaches it with the keyboard or activates it. The first time the link shows
 * the address and the page stays where it is: until then it is a button, also for a screen
 * reader and for the space bar. After that it is a normal email link. A link with the words
 * of who wrote the page (data-named) keeps them, with the address after them.
 *
 * A link with a message ready opens the email program at once, and its text does not change.
 *
 * Without this script the link goes to the contact page.
 */
(function () {
  'use strict';

  const SHOWS_THE_ADDRESS = 'a[data-email]:not([data-body])';

  function linkOf(event) {
    return event.target.closest ? event.target.closest('a[data-email]') : null;
  }

  // The address and, after a question mark, the subject that staff gave to the link.
  function partsOf(link) {
    const bytes = Uint8Array.from(atob(link.dataset.email), (letter) => letter.charCodeAt(0));
    const [address, ...rest] = new TextDecoder().decode(bytes).split('?');
    return { address, query: rest.join('?') };
  }

  // Before the click too: "copy the address" in the menu of the browser needs it.
  function prepare(link) {
    const { subject, body } = link.dataset;
    const { address, query } = partsOf(link);
    let target = `mailto:${encodeURI(address)}`;
    if (body) {
      const lines = body.replace(/\r?\n/g, '\r\n');
      target += `?subject=${encodeURIComponent(subject)}&body=${encodeURIComponent(lines)}`;
    } else if (query) {
      target += `?${query}`;
    }
    link.href = target;
  }

  function onApproach(event) {
    const link = linkOf(event);
    if (link) prepare(link);
  }

  document.querySelectorAll(SHOWS_THE_ADDRESS).forEach((link) => {
    link.setAttribute('role', 'button');
  });

  document.addEventListener('pointerover', onApproach);
  document.addEventListener('focusin', onApproach);

  // The space bar works on a button, and would scroll the page.
  document.addEventListener('keydown', (event) => {
    const link = linkOf(event);
    if (event.key !== ' ' || !link || !link.matches(SHOWS_THE_ADDRESS)) return;
    event.preventDefault();
    link.click();
  });

  // A click is also Enter on the keyboard, a touch and the command of a screen reader.
  document.addEventListener('click', (event) => {
    const link = linkOf(event);
    if (!link) return;
    prepare(link);
    if (link.dataset.body) return;
    event.preventDefault();
    const { address } = partsOf(link);
    if (link.hasAttribute('data-named')) link.append(` (${address})`);
    else link.textContent = address;
    ['data-email', 'role', 'title'].forEach((name) => link.removeAttribute(name));
  });
})();
