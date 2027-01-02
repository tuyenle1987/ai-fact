// The page's errors from the first time this runs in it, as the Mac check's listeners catch them (web/fresh/
// first-run.spec.ts): uncaught errors and rejections, console.error, failed loads, requests failed (not a city poll
// with no answer) or answered 4xx/5xx. A function body, as WebDriver's Execute Script runs it: tests/linux/browser.py
// sends it as is, web/e2e/page.spec.ts wraps it in a function. Each run returns every error so far; the first installs.
const w = window;
if (!Array.isArray(w.pageErrors)) {
  const seen = (w.pageErrors = []),
    loads = new Set(), // each URL an element's error event gave
    looked = new WeakSet(), // each resource timing entry read so far
    since = w.performance.now();
  const where = (url) => {
    const u = new URL(url, w.location.href);
    return u.origin === w.location.origin ? u.pathname + u.search : u.href;
  };
  // the city's polls: the page catches one that fails (web/src/tasks.ts) and asks again 15 s on (web/src/waiting.ts)
  const poll = (url) => ["/api/runs", "/api/progress"].includes(new URL(url, w.location.href).pathname);
  // in the capture phase: an element's failed load fires error at the element, and it does not bubble, so only this
  // phase sees it from window. A script's error fires at window itself
  w.addEventListener(
    "error",
    (e) => {
      const t = e.target;
      if (t && t.tagName) {
        const url = String(t.currentSrc || t.src || t.href || "");
        loads.add(url);
        seen.push(`${t.tagName.toLowerCase()} ${url && where(url)} failed to load`);
      } else seen.push(`error: ${e.message}`);
    },
    true,
  );
  w.addEventListener("unhandledrejection", (e) => seen.push(`unhandled rejection: ${String(e.reason)}`));
  const log = w.console.error;
  w.console.error = (...a) => {
    seen.push(`console.error: ${a.map(String).join(" ")}`);
    return log.apply(w.console, a);
  };
  const fetch0 = w.fetch;
  w.fetch = function (input, init) {
    const method = String((init && init.method) || (input && input.method) || "GET").toUpperCase(),
      url = (input && input.url) || String(input),
      at = () => where(url);
    return fetch0.apply(w, arguments).then(
      (r) => {
        if (!r.ok) seen.push(`fetch ${method} ${at()} answered ${r.status}`);
        return r;
      },
      (err) => {
        if (!poll(url)) seen.push(`fetch ${method} ${at()} failed: ${String(err)}`); // one answered 4xx/5xx counts, above
        throw err;
      },
    );
  };
  // each run, from resource timing: any other request answered 4xx or 5xx, one started before this ran or made other
  // than by fetch or an element. responseStatus is in Chrome 109 and Firefox 129 on; a browser without it reads none
  w.pageErrorsScan = () => {
    for (const e of w.performance.getEntriesByType("resource")) {
      if (looked.has(e)) continue;
      looked.add(e);
      // skipped: a load the listener above recorded; a fetch started since this ran, left to the wrapper (one made
      // through a fetch kept from before this ran is missed); and /favicon.ico, which the Mac check skips: the page
      // has no icon, so the browser asks for that one itself
      const skip =
        loads.has(e.name) || (e.initiatorType === "fetch" && e.startTime >= since) || e.name.endsWith("/favicon.ico");
      if (e.responseStatus >= 400 && !skip)
        seen.push(`${e.initiatorType} ${where(e.name)} answered ${e.responseStatus}`);
    }
  };
  // room for the entries the later runs read: a full buffer drops new ones
  w.performance.setResourceTimingBufferSize(100000);
}
w.pageErrorsScan();
return w.pageErrors;
