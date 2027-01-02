import type { ConsoleMessage } from "@playwright/test";

// A console message the Mac check counts as a page error. Not the browser's own request for /favicon.ico (the page
// has no icon, and the server answers it 404), nor a city poll that got no answer, as tests/linux/page_errors.js
// skips one: the page catches it and asks again 15 s on. A poll answered 400 or more still counts.
const POLLS = ["/api/runs", "/api/progress"];

export function counted(m: ConsoleMessage): boolean {
  const url = m.location().url;
  const poll = POLLS.includes(new URL(url, "http://localhost").pathname);
  const unanswered = poll && m.text().startsWith("Failed to load resource: net::"); // an answer: "the server responded…"
  return m.type() === "error" && !url.endsWith("/favicon.ico") && !unanswered;
}
