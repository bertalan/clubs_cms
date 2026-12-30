/**
 * The page of the backups: shows how a copy goes without a click, and prints the recovery
 * key. The status is a live region, so it only changes when there is something new to say.
 * Without this script the link "Check again now" and the menu of the browser do the same.
 */
(function () {
    "use strict";

    var SECONDS = 5;
    var status = document.getElementById("backups-status");

    function later() {
        window.setTimeout(check, SECONDS * 1000);
    }

    function check() {
        fetch(window.location.href, { credentials: "same-origin" })
            .then(function (response) {
                return response.ok ? response.text() : "";
            })
            .then(function (html) {
                var page = new DOMParser().parseFromString(html, "text/html");
                var fresh = page.getElementById("backups-status");
                if (!fresh) {
                    later();
                    return;
                }
                if (fresh.innerHTML !== status.innerHTML) {
                    var hadFocus = status.contains(document.activeElement);
                    status.innerHTML = fresh.innerHTML;
                    if (hadFocus) {
                        status.focus();
                    }
                }
                if (fresh.hasAttribute("data-active")) {
                    later();
                    return;
                }
                // The new row. What somebody is typing in the form stays.
                var table = document.getElementById("backups-history");
                var newTable = page.getElementById("backups-history");
                if (table && newTable) {
                    table.parentNode.replaceWith(newTable.parentNode);
                }
            })
            .catch(later);
    }

    if (status && status.hasAttribute("data-active")) {
        later();
    }

    document.querySelectorAll("[data-print]").forEach(function (button) {
        button.hidden = false;
        button.addEventListener("click", function () {
            window.print();
        });
    });
})();
