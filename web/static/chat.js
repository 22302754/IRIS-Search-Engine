/* IRIS assistant. Works in two places:
   - the floating chat window on every page ([data-chat-widget]): the conversation is kept for this browser tab
     (sessionStorage), so it is still there on the next page; the round button opens and closes it;
   - the full page /chat (main[data-chat]).
   Each question is sent to GET /chat/ask. Without JavaScript the button and the forms simply open /chat.
   Sentence HTML comes from the server already escaped (question words in <strong>); everything else is text. */
(function () {
  "use strict";

  if (!window.fetch) { return; }
  var STORE = "iris-chat";
  var OPEN = "iris-chat-open";
  var MAX_TURNS = 20;
  var KIND_LABELS = { service: "Official service", date: "Academic date", guide: "Official guide" };

  function el(tag, className, text) {
    var node = document.createElement(tag);
    if (className) { node.className = className; }
    if (text !== undefined && text !== null) { node.textContent = text; }
    return node;
  }

  function link(href, text) {
    var a = el("a", null, text);
    a.href = href;
    return a;
  }

  function read(key, fallback) {
    try { var value = JSON.parse(window.sessionStorage.getItem(key)); return value === null ? fallback : value; }
    catch (error) { return fallback; }
  }

  function write(key, value) {
    try { window.sessionStorage.setItem(key, JSON.stringify(value)); } catch (error) { /* storage off */ }
  }

  function setup(root, persist) {
    var log = root.querySelector("[data-chat-log]");
    var form = root.querySelector("[data-chat-form]");
    if (!log || !form) { return null; }
    var input = form.querySelector("input[name=q]");
    var button = form.querySelector("button");
    var logo = root.querySelector(".chat-avatar img");

    function scrollDown() {
      if (root.classList.contains("chat-panel")) { log.scrollTop = log.scrollHeight; return; }
      var last = log.lastElementChild;
      if (last && last.scrollIntoView) { last.scrollIntoView({ block: "nearest" }); }
    }

    function userTurn(text) {
      var li = el("li", "chat-turn chat-user");
      li.appendChild(el("div", "chat-bubble", text));
      log.appendChild(li);
    }

    function botTurn() {
      var li = el("li", "chat-turn chat-bot");
      var avatar = el("span", "chat-avatar");
      avatar.setAttribute("aria-hidden", "true");
      if (logo) { var img = el("img"); img.src = logo.src; img.alt = ""; avatar.appendChild(img); }
      var bubble = el("div", "chat-bubble");
      li.appendChild(avatar);
      li.appendChild(bubble);
      log.appendChild(li);
      return { li: li, bubble: bubble };
    }

    function card(data) {
      var box = el("div", "chat-card");
      box.appendChild(el("p", "chat-card-kind", KIND_LABELS[data.kind] || "Official CIU"));
      var title = el("p", "chat-card-title");
      title.appendChild(link(data.url, data.title));
      box.appendChild(title);
      if (data.date_label) { box.appendChild(el("p", "chat-card-date", data.date_label)); }
      if (data.summary) { box.appendChild(el("p", "chat-card-text", data.summary)); }
      return box;
    }

    function fill(turn, reply) {
      var bubble = turn.bubble;
      bubble.textContent = "";
      turn.li.setAttribute("data-kind", reply.kind);
      bubble.appendChild(el("p", "chat-message", reply.message));
      (reply.campus || []).forEach(function (data) { bubble.appendChild(card(data)); });
      if (reply.sentences && reply.sentences.length) {
        var ol = el("ol", "chat-answer");
        reply.sentences.forEach(function (sentence) {
          var li = el("li");
          var quote = el("blockquote");
          quote.innerHTML = sentence.html;          // escaped by the server
          var source = el("p", "chat-source");
          source.appendChild(link(sentence.url, sentence.title));
          if (sentence.site_label) { source.appendChild(document.createTextNode(" · " + sentence.site_label)); }
          li.appendChild(quote);
          li.appendChild(source);
          ol.appendChild(li);
        });
        bubble.appendChild(ol);
      }
      if (reply.kind !== "greeting" && reply.kind !== "offline") {
        var more = el("p", "chat-more");
        more.appendChild(link(reply.search_url, "See all search results for “" + reply.question + "” →"));
        bubble.appendChild(more);
      }
    }

    function reset() {
      Array.prototype.slice.call(log.children).forEach(function (li) {
        if (!li.hasAttribute("data-chat-greeting")) { log.removeChild(li); }
      });
      write(STORE, []);
      input.focus();
    }

    if (persist) {                                   // the conversation so far, from an earlier page
      read(STORE, []).forEach(function (item) {
        if (!item || !item.reply) { return; }
        userTurn(item.q);
        fill(botTurn(), item.reply);
      });
    }

    form.addEventListener("submit", function (event) {
      event.preventDefault();
      var question = input.value.trim();
      if (!question || button.disabled) { return; }
      userTurn(question);
      var turn = botTurn();
      turn.bubble.appendChild(el("p", "chat-message chat-thinking", "Reading the crawled pages"));
      input.value = "";
      button.disabled = true;
      scrollDown();
      fetch("/chat/ask?q=" + encodeURIComponent(question), { headers: { Accept: "application/json" } })
        .then(function (response) {
          if (!response.ok) { throw new Error("HTTP " + response.status); }
          return response.json();
        })
        .then(function (reply) {
          fill(turn, reply);
          if (persist) {
            var saved = read(STORE, []);
            saved.push({ q: question, reply: reply });
            write(STORE, saved.slice(-MAX_TURNS));
          }
        })
        .catch(function () {
          turn.bubble.textContent = "";
          turn.bubble.appendChild(el("p", "chat-message", "Something went wrong. Please try again."));
        })
        .then(function () {
          button.disabled = false;
          input.focus();
          scrollDown();
        });
    });

    return { reset: reset, scrollDown: scrollDown, input: input };
  }

  // the full page
  var page = document.querySelector("main[data-chat]");
  if (page) { setup(page, false); }

  // the floating window
  var widget = document.querySelector("[data-chat-widget]");
  if (!widget) { return; }
  var panel = widget.querySelector("[data-chat]");
  var toggle = widget.querySelector("[data-chat-toggle]");
  var chat = setup(panel, true);
  if (!chat || !toggle) { return; }

  function show(open, focus) {
    panel.hidden = !open;
    widget.classList.toggle("is-open", open);
    toggle.setAttribute("aria-expanded", open ? "true" : "false");
    toggle.setAttribute("aria-label", open ? "Close Ask IRIS" : "Ask IRIS");
    write(OPEN, open);
    if (open) {
      chat.scrollDown();
      if (focus) { chat.input.focus(); }
    } else if (focus) {
      toggle.focus();
    }
  }

  toggle.addEventListener("click", function (event) {
    event.preventDefault();
    show(panel.hidden, true);
  });
  widget.querySelector("[data-chat-close]").addEventListener("click", function () { show(false, true); });
  widget.querySelector("[data-chat-clear]").addEventListener("click", function () { chat.reset(); });
  document.addEventListener("keydown", function (event) {
    if (event.key === "Escape" && !panel.hidden) { show(false, true); }
  });
  if (read(OPEN, false)) { show(true, false); }    // it was open on the previous page
}());
