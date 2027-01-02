// Small helpers every screen uses.

export function byId<T extends HTMLElement = HTMLElement>(id: string): T {
  const el = document.getElementById(id);
  if (!el) throw new Error(`#${id} is not on the page`);
  return el as T;
}

export function maybeId<T extends HTMLElement = HTMLElement>(id: string): T | null {
  return document.getElementById(id) as T | null;
}

export type Field = HTMLInputElement | HTMLSelectElement | HTMLTextAreaElement;
export const field = (id: string): Field => byId<Field>(id);

export function uid(): string {
  return Math.random().toString(36).slice(2, 9);
}

let toastTimer: number | undefined;
export function toast(m: string): void {
  const t = byId("toast");
  t.textContent = m;
  t.classList.add("show");
  clearTimeout(toastTimer);
  // a refusal is a whole sentence: 50 ms a character gives it about 3 words a second
  toastTimer = window.setTimeout(() => t.classList.remove("show"), Math.max(1400, 50 * m.length));
}

// Quotes too: names and targets fill value="..." attributes, where a bare quote would end the attribute.
const ENTITIES: Record<string, string> = { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" };
export function esc(s: string | null | undefined): string {
  return (s || "").replace(/[&<>"']/g, (c) => ENTITIES[c]);
}

export function slug(s: string | null | undefined): string {
  return (
    (s || "item")
      .toLowerCase()
      .replace(/[^a-z0-9]+/g, "-")
      .replace(/^-|-$/g, "") || "item"
  );
}

export function nowStr(): string {
  return new Date().toLocaleString();
}

export function pbWhen(s: string | null | undefined): string {
  return s ? new Date(s).toLocaleString([], { month: "short", day: "numeric", hour: "numeric", minute: "2-digit" }) : "";
}

export function diffHtml(d: string | undefined): string {
  return `<pre class="diff">${(d || "")
    .split("\n")
    .filter((l) => !/^(---|\+\+\+) /.test(l))
    .map((l) => `<span class="${l[0] === "+" ? "add" : l[0] === "-" ? "del" : ""}">${esc(l)}</span>`)
    .join("\n")}</pre>`;
}

/** The first ticket key in a text, e.g. PROJ-1234; "" when there is none. */
export function ticketKey(text: string | undefined): string {
  return ((text || "").match(/[A-Z][A-Z0-9]*-\d+/) || [""])[0];
}
