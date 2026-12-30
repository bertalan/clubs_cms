/**
 * Pages of two-step verification: what the scripts of allauth leave out.
 * Without JavaScript the codes still work; the buttons that need it stay hidden.
 */
(function () {
    'use strict';

    function say(id) {
        const place = document.getElementById(id);
        if (!place) return;
        // Text put in after the page has loaded: screen readers announce it.
        place.hidden = false;
        place.textContent = place.dataset.message;
    }

    document.querySelectorAll('[data-needs-passkeys]').forEach(function (button) {
        button.hidden = false;
        if (!window.PublicKeyCredential) {
            button.disabled = true;
            say('two-step-unsupported');
        }
    });
    document.addEventListener('allauth.error', function () {
        say('two-step-error');
    });

    // Only over HTTPS or on this computer
    if (navigator.clipboard) {
        document.querySelectorAll('[data-copy]').forEach(function (button) {
            button.hidden = false;
            button.setAttribute('aria-live', 'polite');
            button.addEventListener('click', async function () {
                await navigator.clipboard.writeText(button.dataset.copy);
                button.textContent = button.dataset.done;
            });
        });
    }

    document.querySelectorAll('[data-print]').forEach(function (button) {
        button.hidden = false;
        button.addEventListener('click', function () { window.print(); });
    });
})();
