import type { Plugin } from "vite";
import { defineConfig } from "vitest/config";

// The build goes into the Python package, which `ai-fact serve` serves and the wheel ships, as ONE
// index.html like the page before it: it still opens from disk (file:// blocks a module script it must
// fetch) and publishes as one file. Anything the build cannot inline fails the build.
function inlined(): Plugin {
  return {
    name: "ai-fact-inline",
    enforce: "post",
    generateBundle(_, bundle) {
      const page = bundle["index.html"];
      if (page?.type !== "asset" || typeof page.source !== "string") throw new Error("the build made no index.html");
      let html = page.source;
      for (const [name, out] of Object.entries(bundle)) {
        if (out === page) continue;
        const js = out.type === "chunk";
        const tag = js ? `<script type="module" crossorigin src="/${name}"></script>` : `<link rel="stylesheet" crossorigin href="/${name}">`;
        const body = js ? out.code : out.source;
        if (!html.includes(tag) || typeof body !== "string") throw new Error(`cannot inline ${name} into index.html`);
        // \x3C: a "</script" or "<!--" in the code would end or derail the inline script
        const inline = js ? `<script type="module">${body.replace(/<(\/script|!--)/gi, "\\x3C$1")}</script>` : `<style>${body}</style>`;
        html = html.replace(tag, () => inline);
        delete bundle[name];
      }
      page.source = html;
    },
  };
}

export default defineConfig({
  plugins: [inlined()],
  build: { outDir: "../src/ai_fact/static", emptyOutDir: true, modulePreload: false }, // one file: nothing to preload
  test: { environment: "jsdom", include: ["test/**/*.test.ts"] },
});
