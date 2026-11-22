// Reader site only.
// - The "Abonneren" pop-up: htmx loads the form into #subscribe-dialog;
//   submitting it opens an email (mailto:) with the chosen newsletters.
// - The menu tabs on phones (.phone-tabs, see reader.css) stick to the top once
//   the header has scrolled away; they slide away while scrolling down and come
//   back when scrolling up.
// - The articles overview (/artikelen): clicking a row opens or closes its whole
//   summary and tags; "Compact" / "Uitgebreid" closes or opens them all, and is
//   remembered per browser (articles.html applies it before the rows render).
(function () {
  "use strict";

  var tabs = document.querySelector(".phone-tabs");
  var topbar = document.querySelector(".topbar");
  if (tabs && topbar) {
    var lastY = window.scrollY;
    window.addEventListener("scroll", function () {
      var y = window.scrollY, delta = y - lastY;
      var stuck = y > topbar.offsetHeight + tabs.offsetHeight;  // header gone and the tabs pinned
      if (!stuck || delta < -6) tabs.classList.remove("hidden");
      else if (delta > 6) tabs.classList.add("hidden");
      if (Math.abs(delta) > 6) lastY = y;  // ignore jitter, but follow real movement
    }, { passive: true });
  }

  var root = document.documentElement;

  function showView() {
    Array.prototype.forEach.call(document.querySelectorAll(".view-switch [data-view]"), function (button) {
      button.setAttribute("aria-pressed", String(button.dataset.view === root.dataset.articleView));
    });
  }
  showView();

  document.addEventListener("click", function (event) {
    var button = event.target.closest(".view-switch [data-view]");
    if (!button) return;
    root.dataset.articleView = button.dataset.view;
    try { localStorage.setItem("articleView", button.dataset.view); } catch (e) {}
    Array.prototype.forEach.call(document.querySelectorAll(".article-row.open"), function (row) { toggleRow(row, false); });
    showView();
  });

  function toggleRow(row, open) {
    row.classList.toggle("open", open);
    var button = row.querySelector(".row-toggle");
    if (button) {
      button.setAttribute("aria-expanded", String(open));
      button.setAttribute("aria-label", open ? "Samenvatting inklappen" : "Hele samenvatting en tags tonen");
    }
  }

  // A click anywhere in a row opens or closes it, except on its links (title, tags,
  // scores) and when the click ended a text selection.
  document.addEventListener("click", function (event) {
    var row = event.target.closest(".article-row");
    if (!row || root.dataset.articleView === "full") return;
    var onToggle = event.target.closest(".row-toggle");
    if (!onToggle && (event.target.closest("a, .chip") || String(window.getSelection()))) return;
    toggleRow(row, !row.classList.contains("open"));
  });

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
