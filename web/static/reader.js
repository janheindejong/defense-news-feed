// Reader site only.
// - The "Abonneren" pop-up: htmx loads the form into #subscribe-dialog;
//   submitting it opens an email (mailto:) with the chosen newsletters.
// - The tab bar on phones (.tabbar, see reader.css) slides away while scrolling
//   down and comes back when scrolling up, near the top or at the very bottom.
(function () {
  "use strict";

  var tabbar = document.querySelector(".tabbar");
  if (tabbar) {
    var lastY = window.scrollY;
    window.addEventListener("scroll", function () {
      var y = window.scrollY, delta = y - lastY;
      var atBottom = window.innerHeight + y >= document.documentElement.scrollHeight - 4;
      if (y < 60 || atBottom || delta < -6) tabbar.classList.remove("hidden");
      else if (delta > 6) tabbar.classList.add("hidden");
      if (Math.abs(delta) > 6) lastY = y;  // ignore jitter, but follow real movement
    }, { passive: true });
  }

  document.addEventListener("htmx:afterSwap", function (event) {
    var dialog = event.detail.target;
    if (dialog.id === "subscribe-dialog" && !dialog.open) dialog.showModal();
  });

  document.addEventListener("click", function (event) {
    if (!event.target.matches(".subscribe-form [data-close]")) return;
    var dialog = event.target.closest("dialog");
    if (dialog) dialog.close();
    else window.history.back();  // the stand-alone /abonneren page
  });

  document.addEventListener("submit", function (event) {
    var form = event.target;
    if (!form.matches(".subscribe-form")) return;
    event.preventDefault();
    var feeds = Array.prototype.map.call(
      form.querySelectorAll('input[name="nieuwsfeed"]:checked'), function (box) { return box.value; });
    var hint = form.querySelector(".subscribe-hint");
    hint.hidden = feeds.length > 0;
    if (!feeds.length) return;
    var body = "Hallo,\r\n\r\nIk wil graag de volgende nieuwsbrieven elke maandag per e-mail ontvangen:\r\n\r\n" +
      feeds.map(function (name) { return "- " + name; }).join("\r\n") + "\r\n\r\nGroet,\r\n";
    window.location.href = "mailto:" + form.dataset.to +
      "?subject=" + encodeURIComponent(form.dataset.subject) + "&body=" + encodeURIComponent(body);
    var dialog = form.closest("dialog");
    if (dialog) dialog.close();
  });
})();
