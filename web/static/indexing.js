/* IRIS Indexing page: start and stop indexing, and watch the crawl live.
   While a job is active the page asks GET /indexing/status every second and redraws the progress, the counts,
   the crawl queue and the list of indexed websites. Without JavaScript the forms still work (the page reloads). */
(function () {
  "use strict";

  var root = document.querySelector("[data-indexing]");
  if (!root || !window.fetch) { return; }
  var form = root.querySelector("[data-index-form]");
  var stopForm = root.querySelector("[data-stop-form]");
  var errorBox = root.querySelector("[data-index-error]");
  var panel = root.querySelector("[data-job]");
  var STATUS = { queued: "Starting", crawling: "Crawling", indexing: "Building the index", done: "Done",
                 stopped: "Stopped", failed: "Failed", interrupted: "Interrupted" };
  var timer = null;
  var stoppedClock = null;
  var lastActive = false;

  function field(name) { return root.querySelector('[data-field="' + name + '"]'); }
  function el(tag, className, text) {
    var node = document.createElement(tag);
    if (className) { node.className = className; }
    if (text !== undefined && text !== null) { node.textContent = String(text); }
    return node;
  }
  function setText(name, value) { var node = field(name); if (node) { node.textContent = value; } }
  function clock(seconds) {
    seconds = Math.max(0, seconds || 0);
    var s = seconds % 60;
    return Math.floor(seconds / 60) + ":" + (s < 10 ? "0" : "") + s;
  }
  function showError(message) {
    errorBox.textContent = message || "";
    errorBox.hidden = !message;
  }

  // Why nothing was saved, from how the start address ended (queue.first: status and note)
  var TRY = " Try another website.";
  function nothingSaved(first) {
    var note = first ? String(first.note || "") : "";
    if (first && first.status === "error") {
      if (note === "403" || note === "401") {
        return "The website refused the crawler (HTTP " + note + "), so no page could be downloaded. " +
          "Many big websites block crawlers that run on cloud servers; IRIS does not try to get around that." + TRY;
      }
      if (note === "404" || note === "410") {
        return "The start address was not found (HTTP " + note + "). Check the address and try again.";
      }
      if (/^\d+$/.test(note)) {
        return "The website answered with an error (HTTP " + note + "), so no page could be downloaded. " +
          "Try again later, or try another website.";
      }
      return "The website could not be reached (" + (note || "no answer") + "). Check the address, " +
        "or try again later.";
    }
    if (first && first.status === "skipped" && note === "robots.txt") {
      return "The website's robots.txt asks crawlers not to visit this address, and IRIS respects that." + TRY;
    }
    return "No page was saved from this address. Its links may lead to another website (for example " +
      "www.wikipedia.org links to en.wikipedia.org), or the page may be only a menu. Try a more specific " +
      "address.";
  }

  var ORDER = ["saved", "skipped", "error", "downloading", "waiting"];
  function queueList(list, items) {                     // the one list: finished, downloading, waiting
    list.textContent = "";
    if (!items || !items.length) { list.appendChild(el("li", "index-empty", "The queue is empty.")); return; }
    items.forEach(function (item) {
      var li = el("li", "q-" + item.status);
      li.appendChild(el("span", "q-num", item.number ? "#" + item.number : ""));
      li.appendChild(el("span", "index-link", item.url));
      li.appendChild(el("span", "qs qs-" + item.status, item.status + (item.note ? ": " + item.note : "")));
      list.appendChild(li);
    });
  }
  function queueCounts(box, counts, size) {
    box.textContent = "";
    ORDER.forEach(function (name) {
      var value = counts && counts[name] !== undefined ? counts[name] : (name === "waiting" ? size : 0);
      var chip = el("span", "qs qs-" + name, name + " ");
      chip.appendChild(el("b", null, value));
      box.appendChild(chip);
    });
  }

  function post(url, body) {
    return fetch(url, {
      method: "POST",
      headers: { "Content-Type": "application/json", Accept: "application/json" },
      body: JSON.stringify(body || {})
    }).then(function (response) {
      return response.json().then(function (data) {
        if (!response.ok) { throw new Error(data.error || "Something went wrong."); }
        return data;
      });
    });
  }

  function drawSites(sites) {
    var tbody = field("sites").querySelector("tbody");
    tbody.textContent = "";
    if (!sites.length) {
      var row = el("tr", "index-empty-row");
      var cell = el("td", null, "No website is indexed yet. Type an address above and press Start indexing.");
      cell.colSpan = 5;
      row.appendChild(cell);
      tbody.appendChild(row);
      return;
    }
    sites.forEach(function (site) {
      var tr = el("tr");
      var name = el("td"); name.appendChild(el("b", null, site.site)); tr.appendChild(name);
      tr.appendChild(el("td", "index-link", site.start_url || ""));
      tr.appendChild(el("td", null, site.pages));
      tr.appendChild(el("td", null, site.last_indexed_at ? new Date(site.last_indexed_at).toLocaleString() : ""));
      var actions = el("td", "index-actions");
      var search = el("a", null, "Search");
      search.href = "/search-engine?site=" + encodeURIComponent(site.site);
      actions.appendChild(search);
      if (site.start_url) {
        var again = el("button", null, "Re-index");
        again.type = "button";
        again.addEventListener("click", function () { siteAction(site.site, "reindex"); });
        actions.appendChild(again);
      }
      var remove = el("button", "danger", "Delete");
      remove.type = "button";
      remove.addEventListener("click", function () {
        if (window.confirm("Delete " + site.site + " and its " + site.pages + " pages?")) { siteAction(site.site, "delete"); }
      });
      actions.appendChild(remove);
      tr.appendChild(actions);
      tbody.appendChild(tr);
    });
  }

  function draw(state) {
    var job = state.job;
    var active = !!(job && job.active);
    form.querySelectorAll("input, select, button").forEach(function (node) { node.disabled = active; });
    stopForm.querySelector("button").disabled = !active || (job && job.stop_requested);
    drawSites(state.sites || []);
    if (!job) { panel.hidden = true; return active; }

    panel.hidden = false;
    var progress = job.progress || {};
    var queue = progress.queue || {};
    var status = field("status");
    var stopped = job.stop_requested && job.active;          // pressed Stop: show it at once
    // after Stop the job is "stopped" at once; its process adds the last pages to the index in the background
    var finishing = job.status === "stopped" && !progress.index && !job.error;
    status.textContent = stopped ? "Stopped" : (STATUS[job.status] || job.status);
    status.setAttribute("data-status", stopped ? "stopped" : job.status);
    setText("site", job.site);
    setText("url", job.url);
    setText("time", stoppedClock && job.active ? stoppedClock : clock(job.seconds));
    if (!job.active) { stoppedClock = null; }
    var stage = { queued: 1, crawling: 1, indexing: 3, done: 5, stopped: 5 }[job.status] || 0;
    if (stopped) { stage = 3; }
    field("stages").setAttribute("data-stage", stage);
    setText("stage1", (progress.downloaded || 0) + " downloaded");
    setText("stage2", (progress.saved || 0) + " saved");
    setText("stage3", progress.index ? progress.index.terms + " terms · " + progress.index.postings + " postings"
                                     : (stage === 3 ? "building…" : finishing ? "finishing in the background…"
                                                                              : "after the crawl"));
    var ready = field("stage4");
    ready.textContent = "";
    if (stage === 5) { var go = el("a", null, "Search now"); go.href = "/search-engine"; ready.appendChild(go); }
    else { ready.textContent = "–"; }
    var message = job.pages_saved + " pages saved";
    if (stopped) { message += " · stopped; saving the pages found so far in the index…"; }
    else if (finishing) {
      message += " · stopped. The last pages are being added to the index in the background (a few seconds); " +
        "you can start a new indexing now.";
    }
    else if (job.status === "indexing") { message += " · building the index…"; }
    if (!job.active && job.pages_saved === 0 && (job.status === "done" || job.status === "stopped")) {
      message = nothingSaved(queue.first);
    }
    if ((job.status === "done" || job.status === "stopped") && progress.index) {
      message += " · index: " + progress.index.terms + " terms, " + progress.index.postings + " postings";
    }
    if (job.error) { message += " · " + job.error; }
    setText("message", message);
    setText("queue_size", queue.size || 0);
    setText("queue_count", (queue.size || 0) + " waiting");
    setText("downloaded", progress.downloaded || 0);
    setText("saved", progress.saved || 0);
    setText("duplicates", queue.duplicates || 0);
    setText("robots", progress.robots_forbidden || 0);
    setText("errors", progress.errors || 0);
    queueList(field("queue"), queue.items || queue.next);
    queueCounts(field("queue_counts"), queue.counts, queue.size || 0);
    var more = queue.dropped ? queue.dropped - ((queue.next || []).length)
                             : (queue.size || 0) - ((queue.next || []).length);
    field("queue_more").hidden = more <= 0;
    setText("queue_more", "+ " + more + (queue.dropped ? " more not downloaded (stopped)" : " more waiting"));
    field("done").hidden = !(job.status === "done" || job.status === "stopped");
    finishingPolls = finishing ? finishingPolls + 1 : 0;
    keepPolling = active || (finishing && finishingPolls < 120);   // follow the background index for 2 minutes
    return active;
  }

  var keepPolling = false, finishingPolls = 0;

  function refresh() {
    return fetch("/indexing/status", { headers: { Accept: "application/json" } })
      .then(function (response) { return response.json(); })
      .then(function (state) {
        if (state.error) { showError(state.error); return; }
        var active = draw(state);
        if (lastActive && !active) { showError(""); }
        lastActive = active;
        schedule(keepPolling);
      })
      .catch(function () { schedule(lastActive); });
  }

  function schedule(active) {
    window.clearTimeout(timer);
    if (active) { timer = window.setTimeout(refresh, 1000); }
  }

  function siteAction(site, action) {
    showError("");
    post("/indexing/sites/" + encodeURIComponent(site) + "/" + action)
      .then(refresh)
      .catch(function (error) { showError(error.message); });
  }

  form.addEventListener("submit", function (event) {
    event.preventDefault();
    showError("");
    var url = form.querySelector("[name=url]").value.trim();
    form.querySelector("button").disabled = true;
    post("/indexing/start", { url: url })
      .then(function () { form.reset(); return refresh(); })
      .catch(function (error) { showError(error.message); form.querySelector("button").disabled = false; });
  });

  stopForm.addEventListener("submit", function (event) {
    event.preventDefault();
    stopForm.querySelector("button").disabled = true;
    var status = field("status");                              // Stop means stop: show it before the answer
    status.textContent = "Stopped";
    status.setAttribute("data-status", "stopped");
    stoppedClock = field("time").textContent;                 // the clock stops when Stop is pressed
    post("/indexing/stop").then(refresh).catch(function (error) { showError(error.message); });
  });

  root.querySelectorAll("form[data-confirm]").forEach(function (node) {
    node.addEventListener("submit", function (event) {
      if (!window.confirm(node.getAttribute("data-confirm"))) { event.preventDefault(); }
    });
  });

  try {
    var initial = JSON.parse(document.getElementById("indexing-state").textContent);
    lastActive = draw(initial);
    schedule(lastActive);
  } catch (error) { refresh(); }
}());
