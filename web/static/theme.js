// Light/dark switch in the header (both sites). Light is the default; the
// choice is kept per browser in localStorage. An inline script in base.html's
// <head> applies a stored choice before the page is drawn, so it doesn't flash.
(function () {
  "use strict";

  function apply(dark) {
    if (dark) document.documentElement.dataset.theme = "dark";
    else delete document.documentElement.dataset.theme;
    var button = document.querySelector(".theme-toggle");
    if (button) button.setAttribute("aria-pressed", dark ? "true" : "false");
  }

  document.addEventListener("click", function (event) {
    if (!event.target.closest(".theme-toggle")) return;
    var dark = document.documentElement.dataset.theme !== "dark";
    apply(dark);
    try { localStorage.setItem("theme", dark ? "dark" : "light"); } catch (e) { /* private mode: not remembered */ }
  });

  apply(document.documentElement.dataset.theme === "dark");
})();
