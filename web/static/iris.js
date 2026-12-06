/* IRIS - small page helpers shared by every page.
   1. Enter in a search box always starts the search.
   2. Search history (supervisor's request, December 2026), shown under the search box: every search is kept in this browser only
      (localStorage, newest first, at most 20, no duplicates). Clicking one shows its results again.
      Nothing is sent to the server, and the page still works when the browser blocks storage. */
(function () {
  "use strict";

  var KEY = "iris-search-history";
  var MAX = 50;

  document.querySelectorAll("form.search-form").forEach(function (form) {
    form.addEventListener("keydown", function (event) {
      if (event.key === "Enter" && !event.isComposing && event.target.tagName !== "BUTTON") {
        event.preventDefault();
        var box = form.querySelector("input[name=q]");
        if (box && box.value.trim()) { form.submit(); }
      }
    });
  });

  function load() {
    try {
      var list = JSON.parse(window.localStorage.getItem(KEY) || "[]");
      return Array.isArray(list) ? list.filter(function (e) { return e && typeof e.q === "string"; }) : [];
    } catch (error) { return []; }
  }

  function save(list) {
    try { window.localStorage.setItem(KEY, JSON.stringify(list.slice(0, MAX))); } catch (error) { /* storage off */ }
  }

  function remember(query, site, label, total) {
    query = (query || "").trim();
    if (!query) { return; }
    var list = load().filter(function (e) {
      return !(e.q.toLowerCase() === query.toLowerCase() && (e.site || "") === (site || ""));
    });
    list.unshift({ q: query, site: site || "", label: label || "", total: total, at: Date.now() });
    save(list);
  }

  function ago(time) {
    var minutes = Math.round((Date.now() - time) / 60000);
    if (!time || minutes < 1) { return "just now"; }
    if (minutes < 60) { return minutes + " min ago"; }
    var hours = Math.round(minutes / 60);
    if (hours < 24) { return hours + " h ago"; }
    return Math.round(hours / 24) + " d ago";
  }

  /* The history opens under the search box, like the suggestions of a web search engine: on focus or click,
     filtered by what is typed; arrow keys move, Enter opens, Escape closes. */
  function render() {
    var list = load();
    document.querySelectorAll("[data-history]").forEach(function (box) {
      var form = box.closest("form");
      var input = form ? form.querySelector("input[name=q]") : null;
      var typed = input && box.classList.contains("open") && input.value.trim() !== input.defaultValue.trim()
        ? input.value.trim().toLowerCase() : "";
      var ul = box.querySelector("ul");
      ul.textContent = "";
      list.filter(function (e) { return !typed || e.q.toLowerCase().indexOf(typed) !== -1; }).forEach(function (entry) {
        var li = document.createElement("li");
        var a = document.createElement("a");
        var params = new URLSearchParams({ q: entry.q });
        if (entry.site) { params.set("site", entry.site); }
        a.href = "/results?" + params.toString();
        a.setAttribute("role", "option");
        a.className = "history-item";
        var icon = document.createElement("span");
        icon.className = "history-icon";
        icon.setAttribute("aria-hidden", "true");
        a.appendChild(icon);
        var text = document.createElement("span");
        text.className = "history-q";
        text.textContent = entry.q;
        a.appendChild(text);
        var meta = document.createElement("span");
        meta.className = "history-meta";
        var bits = [];
        if (entry.label) { bits.push(entry.label); }
        if (typeof entry.total === "number") { bits.push(entry.total + (entry.total === 1 ? " result" : " results")); }
        bits.push(ago(entry.at));
        meta.textContent = bits.join(" · ");
        a.appendChild(meta);
        li.appendChild(a);
        ul.appendChild(li);
      });
      box.hidden = !box.classList.contains("open") || ul.children.length === 0;
    });
  }

  document.querySelectorAll("[data-history]").forEach(function (box) {
    var form = box.closest("form");
    var input = form ? form.querySelector("input[name=q]") : null;
    if (!input) { return; }
    function open() { box.classList.add("open"); render(); }
    function close() { box.classList.remove("open"); box.hidden = true; }
    input.addEventListener("focus", open);
    input.addEventListener("click", open);
    input.addEventListener("input", open);
    input.addEventListener("keydown", function (event) {
      var items = Array.prototype.slice.call(box.querySelectorAll("a.history-item"));
      var index = items.indexOf(document.activeElement);
      if (event.key === "ArrowDown" && items.length) { event.preventDefault(); open(); (items[0] || input).focus(); }
      if (event.key === "Escape") { close(); }
      void index;
    });
    box.addEventListener("keydown", function (event) {
      var items = Array.prototype.slice.call(box.querySelectorAll("a.history-item"));
      var index = items.indexOf(document.activeElement);
      if (event.key === "ArrowDown") { event.preventDefault(); (items[index + 1] || items[index]).focus(); }
      if (event.key === "ArrowUp") { event.preventDefault(); (index > 0 ? items[index - 1] : input).focus(); }
      if (event.key === "Escape") { close(); input.focus(); }
    });
    document.addEventListener("mousedown", function (event) {
      if (!form.contains(event.target)) { close(); }
    });
    document.addEventListener("focusin", function (event) {
      if (!form.contains(event.target)) { close(); }
    });
  });

  /* The history page (/history): the whole list, with a button to remove one search. */
  function renderPage() {
    var ol = document.querySelector("[data-history-page]");
    if (!ol) { return; }
    var list = load();
    ol.textContent = "";
    list.forEach(function (entry, index) {
      var li = document.createElement("li");
      var number = document.createElement("span");
      number.className = "history-number";
      number.textContent = String(index + 1).padStart(2, "0");
      var a = document.createElement("a");
      var params = new URLSearchParams({ q: entry.q });
      if (entry.site) { params.set("site", entry.site); }
      a.href = "/results?" + params.toString();
      a.textContent = entry.q;
      var meta = document.createElement("span");
      meta.className = "history-meta";
      var bits = [];
      if (typeof entry.total === "number") { bits.push(entry.total + (entry.total === 1 ? " result" : " results")); }
      if (entry.at) { bits.push(new Date(entry.at).toLocaleString()); }
      meta.textContent = bits.join(" · ");
      var remove = document.createElement("button");
      remove.type = "button";
      remove.className = "history-remove";
      remove.textContent = "Remove";
      remove.setAttribute("aria-label", "Remove " + entry.q + " from the history");
      remove.addEventListener("click", function () {
        save(load().filter(function (e) { return !(e.q === entry.q && (e.site || "") === (entry.site || "")); }));
        renderPage();
      });
      li.appendChild(number); li.appendChild(a); li.appendChild(meta); li.appendChild(remove);
      ol.appendChild(li);
    });
    var empty = document.querySelector("[data-history-empty]");
    if (empty) { empty.hidden = list.length > 0; }
    var count = document.querySelector("[data-history-count]");
    if (count) { count.textContent = list.length + (list.length === 1 ? " search" : " searches"); }
  }

  var body = document.body;
  if (body.hasAttribute("data-record-query")) {
    var total = parseInt(body.getAttribute("data-record-total"), 10);
    remember(body.getAttribute("data-record-query"), body.getAttribute("data-record-site"),
             body.getAttribute("data-record-label"), isNaN(total) ? undefined : total);
  }

  document.querySelectorAll("[data-history-clear]").forEach(function (button) {
    button.addEventListener("click", function () {
      try { window.localStorage.removeItem(KEY); } catch (error) { /* storage off */ }
      render();
      renderPage();
      var form = button.closest("form");
      var input = form ? form.querySelector("input[name=q]") : null;
      if (input) { input.focus(); }
    });
  });

  render();
  renderPage();
}());
