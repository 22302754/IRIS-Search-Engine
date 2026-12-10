/* IRIS - small page helpers shared by every page (supervisor's requests, December 2026).
   1. Enter in a search box always starts the search.
   2. Search history: every search is kept in this browser only (localStorage, newest first, no duplicates).
      Clicking one shows its results again; /history lists them all. Nothing about it is sent to the server,
      and the page still works when the browser blocks storage.
   3. Suggestions while typing combine matching past searches and titles (GET /suggest).
      Arrow keys move, Enter or a click searches, Escape closes. */
(function () {
  "use strict";

  var KEY = "iris-search-history";
  var MAX = 50;

  document.querySelectorAll("form.search-form").forEach(function (form) {
    form.addEventListener("keydown", function (event) {
      if (event.key === "Enter" && !event.isComposing && event.target.tagName === "INPUT") {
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

  function resultsLink(query, site) {
    var params = new URLSearchParams({ q: query });
    if (site) { params.set("site", site); }
    return "/results?" + params.toString();
  }

  function historyMeta(entry) {
    var bits = [];
    if (entry.label) { bits.push(entry.label); }
    if (typeof entry.total === "number") { bits.push(entry.total + (entry.total === 1 ? " result" : " results")); }
    bits.push(ago(entry.at));
    return bits.join(" · ");
  }

  function item(kind, text, href, meta, typed) {
    var li = document.createElement("li");
    var a = document.createElement("a");
    a.href = href;
    a.className = "history-item " + kind;
    a.setAttribute("role", "option");
    var icon = document.createElement("span");
    icon.className = kind === "suggestion" ? "suggest-icon" : "history-icon";
    icon.setAttribute("aria-hidden", "true");
    a.appendChild(icon);
    var label = document.createElement("span");
    label.className = "history-q";
    var lower = text.toLowerCase();
    var at = -1;
    if (typed) {                         // prefer the place where a word starts with the typed letters
      for (var i = lower.indexOf(typed); i !== -1; i = lower.indexOf(typed, i + 1)) {
        if (i === 0 || /[\s(\/\-]/.test(lower.charAt(i - 1))) { at = i; break; }
      }
      if (at === -1) { at = lower.indexOf(typed); }
    }
    if (at >= 0) {                       // the typed letters plain, the rest of the suggestion in bold
      label.appendChild(document.createTextNode(text.slice(0, at)));
      var plain = document.createElement("span");
      plain.className = "typed";
      plain.textContent = text.slice(at, at + typed.length);
      label.appendChild(plain);
      label.appendChild(document.createTextNode(text.slice(at + typed.length)));
    } else {
      label.textContent = text;
    }
    a.appendChild(label);
    if (meta) {
      var m = document.createElement("span");
      m.className = "history-meta";
      m.textContent = meta;
      a.appendChild(m);
    }
    li.appendChild(a);
    return li;
  }

  var suggestCache = Object.create(null);

  function render(box) {
    var boxes = box ? [box] : Array.prototype.slice.call(document.querySelectorAll("[data-history]"));
    var list = load();
    boxes.forEach(function (box) {
      var form = box.closest("form");
      var input = form ? form.querySelector("input[name=q]") : null;
      var openNow = box.classList.contains("open");
      var value = input ? input.value.trim() : "";
      var typed = openNow && input && value && value !== input.defaultValue.trim() ? value.toLowerCase() : "";
      var ul = box.querySelector("ul");
      var title = box.querySelector(".history-title");
      var foot = box.querySelector(".history-foot");
      ul.textContent = "";

      var shown = Object.create(null);
      var past = list.filter(function (e) { return !typed || e.q.toLowerCase().indexOf(typed) !== -1; })
                     .slice(0, typed ? 3 : 8);
      past.forEach(function (entry) {
        shown[entry.q.toLowerCase()] = true;
        ul.appendChild(item("history", entry.q, resultsLink(entry.q, entry.site), typed ? "" : historyMeta(entry), typed));
      });
      var suggestions = typed ? (suggestCache[typed] || []) : [];
      suggestions.forEach(function (text) {
        if (shown[text.toLowerCase()]) { return; }
        shown[text.toLowerCase()] = true;
        ul.appendChild(item("suggestion", text, resultsLink(text, ""), "", typed));
      });

      if (title) { title.hidden = !!typed; }
      if (foot) { foot.hidden = !!typed; }
      box.hidden = !openNow || ul.children.length === 0;
    });
  }

  function fetchSuggestions(box, input, typed) {
    if (typed.length < 2 || suggestCache[typed] || !window.fetch) { render(box); return; }
    fetch("/suggest?q=" + encodeURIComponent(typed))
      .then(function (response) { return response.ok ? response.json() : null; })
      .then(function (data) {
        if (!data) { return; }
        suggestCache[typed] = data.suggestions || [];
        if (document.activeElement === input && input.value.trim().toLowerCase() === typed) { render(box); }
      })
      .catch(function () { /* Keep history visible and retry on future input. */ });
  }

  document.querySelectorAll("[data-history]").forEach(function (box) {
    var form = box.closest("form");
    var input = form ? form.querySelector("input[name=q]") : null;
    if (!input) { return; }
    var timer = null;
    function open() { box.classList.add("open"); render(box); }
    function close() { box.classList.remove("open"); box.hidden = true; }
    input.addEventListener("focus", open);
    input.addEventListener("click", open);
    input.addEventListener("input", function () {
      open();
      clearTimeout(timer);
      var typed = input.value.trim().toLowerCase();
      timer = setTimeout(function () { fetchSuggestions(box, input, typed); }, 150);   // not on every key
    });
    input.addEventListener("keydown", function (event) {
      var items = box.querySelectorAll("a.history-item");
      if (event.key === "ArrowDown" && items.length && !box.hidden) { event.preventDefault(); items[0].focus(); }
      if (event.key === "Escape") { close(); }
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
