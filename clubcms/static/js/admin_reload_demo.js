/**
 * Reload of the demo data: shows how the work goes without a click.
 * The status is a live region, so it only changes when there is something new to say.
 * Without this script the link on the page does the same.
 */
(function () {
    "use strict";

    var SECONDS = 5;

    function check() {
        var status = document.getElementById("reload-demo-status");
        fetch(window.location.href, { credentials: "same-origin" })
            .then(function (response) {
                return response.ok ? response.text() : "";
            })
            .then(function (html) {
                var page = new DOMParser().parseFromString(html, "text/html");
                var fresh = page.getElementById("reload-demo-status");
                if (fresh && fresh.innerHTML !== status.innerHTML) {
                    var hadFocus = status.contains(document.activeElement);
                    status.innerHTML = fresh.innerHTML;
                    if (hadFocus) {
                        status.focus();
                    }
                }
                if (!fresh || fresh.hasAttribute("data-active")) {
                    window.setTimeout(check, SECONDS * 1000);
                }
            })
            .catch(function () {
                window.setTimeout(check, SECONDS * 1000);
            });
    }

    window.setTimeout(check, SECONDS * 1000);
})();
