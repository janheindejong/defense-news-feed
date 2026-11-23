// Admin: every table sorts by a column when its header is clicked; clicking again reverses. A header
// with data-nosort doesn't: its column has no single value to sort on (or, on the Articles page, the
// server sorts it over all pages through a link in the header).
// A row of column groups may sit above the headers (only the last row of headers sorts).
// Numbers (also $1.23, 12.5%, "Week 47") sort high to low first, text A to Z. A cell can give
// its own sort value in data-sort (dates do). A checkbox sorts by whether it's ticked, a text box
// by its value. Rows marked class="total" or data-pin stay at the bottom, and a table with a
// single-cell "nothing here" row isn't sorted. Click handling is delegated, so tables that htmx
// swaps in later sort too. The order isn't remembered: a reload shows the server's order.
(function () {
  "use strict";

  document.documentElement.classList.add("sortable-tables");  // style.css shows the headers as clickable

  var NUMBER = /^[-+]?[$€]?\s*-?[\d,]*\.?\d+\s*%?$/;
  var DATE = /^\d{4}-\d{2}-\d{2}/;  // ISO dates (data-sort) and local times sort as text, newest first

  function cellValue(cell) {
    if (!cell) return "";
    if (cell.dataset.sort !== undefined) return cell.dataset.sort;
    var box = cell.querySelector("input[type=checkbox]");
    if (box) return box.checked ? "1" : "0";
    var input = cell.querySelector("input[type=text], input[type=email]");
    if (input) return input.value.trim();
    return cell.textContent.replace(/\s+/g, " ").trim();
  }

  function asNumber(text) {
    var bare = text.replace(/^week\s+/i, "").split(" ")[0];
    if (!NUMBER.test(bare)) return null;
    return parseFloat(bare.replace(/[$€,%\s+]/g, ""));
  }

  function allHeaders(row) {
    for (var i = 0; i < row.cells.length; i++) {
      if (row.cells[i].tagName !== "TH") return false;
    }
    return row.cells.length > 0;
  }

  // The last of the rows of headers at the top: a table may have a row of column groups above it.
  function headerRow(table) {
    var header = null;
    for (var i = 0; i < table.rows.length && allHeaders(table.rows[i]); i++) header = table.rows[i];
    return header;
  }

  function sortTable(table, column, th) {
    var header = headerRow(table);
    var rows = Array.prototype.slice.call(table.rows, header.rowIndex + 1);
    if (rows.length < 2 || rows.some(function (r) { return r.cells.length === 1 && r.cells[0].colSpan > 1; })) return;
    var pinned = rows.filter(function (r) { return r.classList.contains("total") || r.hasAttribute("data-pin"); });
    var sortable = rows.filter(function (r) { return pinned.indexOf(r) < 0; });

    var values = sortable.map(function (r) { return cellValue(r.cells[column]); });
    var numeric = values.every(function (v) { return v === "" || v === "–" || asNumber(v) !== null; }) &&
                  values.some(function (v) { return asNumber(v) !== null; });
    var dates = !numeric && values.every(function (v) { return v === "" || v === "–" || DATE.test(v); });
    var previous = th.getAttribute("aria-sort");
    var descending = previous ? previous === "ascending" : numeric || dates;  // numbers and dates: highest first

    var keyed = sortable.map(function (row, i) {
      var v = values[i];
      return { row: row, index: i, empty: v === "" || v === "–", key: numeric ? asNumber(v) : v.toLocaleLowerCase() };
    });
    keyed.sort(function (a, b) {
      if (a.empty !== b.empty) return a.empty ? 1 : -1;  // empty cells last, either way
      var order = numeric ? a.key - b.key : a.key.localeCompare(b.key, undefined, { numeric: true });
      if (order === 0) return a.index - b.index;
      return descending ? -order : order;
    });

    var parent = sortable[0].parentNode;
    keyed.forEach(function (k) { parent.appendChild(k.row); });
    pinned.forEach(function (r) { r.parentNode.appendChild(r); });

    Array.prototype.forEach.call(header.cells, function (cell) { cell.removeAttribute("aria-sort"); });
    th.setAttribute("aria-sort", descending ? "descending" : "ascending");
  }

  document.addEventListener("click", function (event) {
    var th = event.target.closest("main table th");
    if (!th || th.hasAttribute("data-nosort") || event.target.closest("a, button, input")) return;
    var table = th.closest("table");
    if (headerRow(table) !== th.parentNode) return;
    sortTable(table, Array.prototype.indexOf.call(th.parentNode.cells, th), th);
  });
})();
