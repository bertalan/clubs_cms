/* Demo site: say in how many minutes everything is deleted, instead of the time. */
(function () {
    "use strict";

    var MINUTE = 60000;
    var texts = document.querySelectorAll("[data-demo-next]");

    function minutesLeft(next, every) {
        var left = next - Date.now();
        // A page that stayed open, or in a cache, knows an old time: the later ones follow.
        if (left <= 0) {
            var passed = -left % every;
            // The worker can start up to half a minute late.
            left = passed < MINUTE ? MINUTE : every - passed;
        }
        return Math.ceil(left / MINUTE);
    }

    function update() {
        texts.forEach(function (text) {
            var minutes = minutesLeft(
                Date.parse(text.dataset.demoNext),
                Number(text.dataset.demoEvery) * MINUTE
            );
            var sentence = minutes === 1
                ? text.dataset.one
                : text.dataset.many.replace("{minutes}", minutes);
            if (text.textContent !== sentence) {
                text.textContent = sentence;
            }
        });
    }

    if (texts.length) {
        update();
        setInterval(update, 10000);
    }
})();
