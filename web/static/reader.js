// Reader site only. The "Abonneren" pop-up: htmx loads the form into
// #subscribe-dialog; submitting it opens an email (mailto:) with the chosen feeds.
(function () {
  "use strict";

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
