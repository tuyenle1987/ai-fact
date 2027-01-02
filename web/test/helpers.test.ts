import { describe, expect, it, vi } from "vitest";
import { diffHtml, esc, slug, ticketKey, toast } from "../src/helpers";
import { effortFor, effortOpts, modelLine } from "../src/models";
import slugCases from "../../tests/slug_cases.json";

describe("helpers", () => {
  it("esc makes text safe in markup and in attribute values", () => {
    expect(esc(`<b a="1" b='2'>&</b>`)).toBe("&lt;b a=&quot;1&quot; b=&#39;2&#39;&gt;&amp;&lt;/b&gt;");
    expect(esc(undefined)).toBe("");
  });

  it("slug keeps letters and digits, joined by dashes", () => {
    expect(slug("  Tackle a Bug -- Ticket! ")).toBe("tackle-a-bug-ticket");
    expect(slug("")).toBe("item");
    expect(slug("!!!")).toBe("item");
  });

  it("slug gives each name in tests/slug_cases.json the slug there, as the server's page_slug must too", () => {
    expect(Object.fromEntries(Object.keys(slugCases).map((name) => [name, slug(name)] as const))).toEqual(slugCases);
  });

  it("ticketKey finds the first ticket key, digits in the project too", () => {
    expect(ticketKey("look at PROJ-1234 then PROJ-9")).toBe("PROJ-1234");
    expect(ticketKey("AB2-77")).toBe("AB2-77");
    expect(ticketKey("no key here")).toBe("");
  });

  it("toast shows a short word for 1.4 s, and a refusal's whole sentence long enough to read it", () => {
    vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout"] });
    document.body.innerHTML = '<div class="toast" id="toast"></div>';
    const shown = () => document.getElementById("toast")?.classList.contains("show");
    toast("rule applied");
    vi.advanceTimersByTime(1399);
    expect(shown()).toBe(true);
    vi.advanceTimersByTime(1);
    expect(shown()).toBe(false);
    // 25 words: at 4 words a second, about 6 s to read
    toast(
      "✕ ~/.claude/CLAUDE.md has a broken ai-fact lessons block (a marker is missing, doubled or out of order), so nothing was changed: fix its markers by hand",
    );
    vi.advanceTimersByTime(6500);
    expect(shown()).toBe(true);
    vi.advanceTimersByTime(3500);
    expect(shown()).toBe(false);
    vi.useRealTimers();
  });

  it("diffHtml colors added and removed lines and drops the file headers", () => {
    expect(diffHtml("--- a\n+++ b\n+new\n-old\n same")).toBe(
      '<pre class="diff"><span class="add">+new</span>\n<span class="del">-old</span>\n<span class=""> same</span></pre>',
    );
  });
});

describe("models", () => {
  it("an effort the model does not take falls to the nearest lower one", () => {
    expect(effortFor("opus", "xhigh")).toBe("xhigh");
    expect(effortFor("claude-opus-4-6", "xhigh")).toBe("high");
    expect(effortFor("claude-opus-4-5", "max")).toBe("high");
    expect(effortFor(undefined, undefined)).toBe("medium");
  });

  it("a model with no effort setting says so", () => {
    expect(effortFor("claude-haiku-4-5", "high")).toBe("");
    expect(effortOpts("claude-haiku-4-5", "high")).toBe(`<option value="">this model has no effort setting</option>`);
    expect(modelLine({ id: "a", name: "a", model: "claude-haiku-4-5" })).toBe("Haiku 4.5 · no effort setting");
    expect(modelLine({ id: "a", name: "a", model: "sonnet", effort: "low" })).toBe("Sonnet · newest · effort low");
  });
});
