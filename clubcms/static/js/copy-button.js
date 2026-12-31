/**
 * A button that copies the value of a field: <button data-copy-from="id of the field"
 * data-status="id of a role=status element" data-done="…" data-failed="…" hidden>.
 * With data-copy="…" it copies that text and needs no field.
 */
(function () {
    'use strict';

    // Only over HTTPS or on this computer. Without it the button stays hidden.
    if (!navigator.clipboard) return;

    document.querySelectorAll('[data-copy-from], [data-copy][data-status]').forEach(function (button) {
        const field = document.getElementById(button.dataset.copyFrom);
        const status = document.getElementById(button.dataset.status);

        function say(text) {
            // Emptied first: the same text again would not be announced.
            status.textContent = '';
            setTimeout(function () { status.textContent = text; }, 100);
        }

        button.hidden = false;
        button.addEventListener('click', function () {
            navigator.clipboard.writeText(field ? field.value : button.dataset.copy).then(
                function () { say(button.dataset.done); },
                function () {
                    say(button.dataset.failed);
                    if (field) field.select();
                }
            );
        });
    });
})();
