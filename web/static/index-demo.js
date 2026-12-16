(() => {
  "use strict";

  const demo = document.querySelector("[data-index-demo]");
  if (!demo) return;

  const form = demo.querySelector("[data-index-form]");
  const input = form.querySelector("input[name=url]");
  const start = form.querySelector('button[type="submit"]');
  const stop = demo.querySelector("[data-index-stop]");
  const status = demo.querySelector("[data-index-status]");
  const results = demo.querySelector("[data-index-results]");
  const steps = new Map();
  for (const element of demo.querySelectorAll("[data-index-step]")) {
    const detail = element.querySelector("[data-step-detail]");
    steps.set(element.dataset.indexStep, {element, detail, initial: detail.textContent});
  }

  let active = null;

  function setStep(name, state, message) {
    const step = steps.get(name);
    step.element.dataset.state = state;
    step.detail.textContent = message;
  }

  function setBusy(busy) {
    start.disabled = busy;
    stop.disabled = !busy;
  }

  function reset() {
    results.replaceChildren();
    for (const [name, step] of steps) setStep(name, "pending", step.initial);
  }

  function showLinks(records) {
    for (const record of records.slice(0, 10)) {
      if (typeof record?.url !== "string") continue;

      let address;
      try {
        address = new URL(record.url);
      } catch {
        continue;
      }
      if (address.protocol !== "https:" && address.protocol !== "http:") continue;

      const item = document.createElement("li");
      const link = document.createElement("a");
      link.className = "index-demo__result-title";
      link.href = address.href;
      link.textContent = typeof record.title === "string" && record.title.trim() ? record.title : address.href;

      const url = document.createElement("p");
      url.className = "index-demo__result-meta";
      url.textContent = address.href;
      item.append(link, url);
      if (record.exact) {
        const badge = document.createElement("span");
        badge.className = "index-demo__result-match";
        badge.textContent = "Exact address";
        item.append(badge);
      }
      results.append(item);
    }
  }

  function displayPause(signal) {
    return new Promise((resolve) => {
      if (signal.aborted) {
        resolve();
        return;
      }
      const timer = window.setTimeout(finish, 220);
      signal.addEventListener("abort", finish, {once: true});

      function finish() {
        window.clearTimeout(timer);
        signal.removeEventListener("abort", finish);
        resolve();
      }
    });
  }

  function resultMessage(data, shown) {
    const campus = data.source === "campus";
    const source = campus ? "the local CIU catalog" : "the IRIS web index";
    if (!data.total) return campus ? "No local CIU catalog matches for this address." : "No matches in the IRIS web index.";
    if (!shown) return "The lookup found matches, but no result links could be displayed.";
    if (shown < data.total) return `Showing ${shown} of ${data.total.toLocaleString()} matches from ${source}.`;
    return `Found ${shown} ${shown === 1 ? "match" : "matches"} in ${source}.`;
  }

  stop.addEventListener("click", () => {
    if (!active) return;
    const run = active;
    active = null;
    run.controller.abort();
    setStep(run.step, "stopped", "Stopped here. Select Start to try again.");
    status.textContent = run.step === "lookup"
      ? "Stopped while checking the index."
      : "Stopped while preparing results.";
    setBusy(false);
  });

  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    if (active) return;
    reset();
    const url = input.value.trim();
    if (!url || url.length > input.maxLength) {
      const message = "Enter a website address up to 2,048 characters.";
      setStep("url", "error", message);
      status.textContent = message;
      input.focus();
      return;
    }

    const run = {controller: new AbortController(), step: "lookup"};
    active = run;
    setBusy(true);
    setStep("url", "done", "Address received.");
    setStep("lookup", "running", "Checking the IRIS index for this address.");
    status.textContent = "Looking up this address…";

    try {
      const response = await fetch(form.action, {
        method: "POST",
        headers: {"Accept": "application/json", "Content-Type": "application/json"},
        body: JSON.stringify({url}),
        signal: run.controller.signal,
      });
      const data = await response.json();
      if (active !== run) return;

      if (response.status === 400) {
        const message = typeof data?.error === "string" ? data.error : "Check the website address and try again.";
        setStep("url", "error", message);
        setStep("lookup", "pending", steps.get("lookup").initial);
        status.textContent = message;
        return;
      }
      if (!response.ok || !data || typeof data.address !== "string" ||
          !["web", "campus"].includes(data.source) || !Number.isInteger(data.total) ||
          data.total < 0 || !Array.isArray(data.results)) {
        throw new Error("Index lookup failed");
      }

      setStep("url", "done", `Address checked: ${data.address}`);
      setStep("lookup", "done", data.source === "campus"
        ? "The web index is unavailable. Checked the local CIU catalog."
        : "Checked the stored IRIS web index.");
      run.step = "results";
      setStep("results", "running", "Preparing result links.");
      status.textContent = "Index lookup complete. Preparing results…";

      await displayPause(run.controller.signal);
      if (active !== run) return;
      showLinks(data.results);
      const message = resultMessage(data, results.childElementCount);
      setStep("results", "done", message);
      status.textContent = message;
    } catch {
      if (active !== run) return;
      const message = "IRIS could not complete the lookup. Try again.";
      setStep(run.step, "error", message);
      status.textContent = message;
    } finally {
      if (active === run) {
        active = null;
        setBusy(false);
      }
    }
  });
})();
