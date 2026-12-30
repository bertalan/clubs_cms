/* Demo site: say in how many minutes everything is deleted, instead of the time. */
(function () {
    "use strict";

    var MINUTE = 60000;
    // The worker can start half a minute late. After this time nobody knows when the next
    // reload is: the page is old, or the worker does not run.
    var LATE = 2 * MINUTE;
    var texts = document.querySelectorAll("[data-demo-next]");

    function sentenceOf(data) {
        var left = Date.parse(data.demoNext) - Date.now();
        if (left < -LATE) {
            return data.late;
        }
        var minutes = Math.max(1, Math.ceil(left / MINUTE));
        return minutes === 1 ? data.one : data.many.replace("{minutes}", minutes);
    }

    function update() {
        texts.forEach(function (text) {
            var sentence = sentenceOf(text.dataset);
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
