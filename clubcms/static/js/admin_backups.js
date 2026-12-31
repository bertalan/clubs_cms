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
                status.removeAttribute("data-active");
                // The new row, and the button for one more copy. What somebody is typing in
                // the form of the settings stays.
                document.getElementById("backups-start").replaceWith(page.getElementById("backups-start"));
                document.getElementById("backups-history").parentNode.replaceWith(
                    page.getElementById("backups-history").parentNode
                );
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
