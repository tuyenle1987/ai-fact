// Playbooks grow from real work: discovery finds where the agent got stuck and drafts them; a person installs them.
import { getJSON, post, query } from "../api";
import { genPlaybook, genPlist } from "../generators";
import { byId, diffHtml, esc, field, maybeId, pbWhen, slug, ticketKey, toast, uid } from "../helpers";
import { hudReview } from "../hud";
import { dockWatch, liveLog } from "../logs";
import { NO_SERVER } from "../sources";
import { app, save, state } from "../state";
import type { Draft, HandSkill, Library, LibraryText, PlaybookView, PlaybooksOverview, Reply, Rule } from "../types";
import { ui } from "../ui";
import { connectorTools } from "../workflow";
import { card, closeForm, hideMenu, showForm } from "./frame";

const JOBS: Record<string, [job: string, freq: string]> = {
  "playbook-miner": ["discover", "daily"],
  "playbook-pruner": ["prune", "monthly"],
}; // run-spec slug: [job, schedule]
const EMPTY: PlaybooksOverview = { drafts: [], installed: [], terms: [], proposals: [], last: {}, schedule: {} };
const fail = (out: HTMLElement, r: Reply): void => {
  out.innerHTML = '<span class="hint">✕ ' + esc(r.error || "failed") + "</span>";
};

export async function openPlaybooks(): Promise<void> {
  hideMenu();
  const fcard = card();
  fcard.innerHTML = `<div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:4px"><b style="font-size:16px" id="pb-title">Playbooks</b><button class="btn sm" id="cf-cancel">✕</button></div>
      <p class="hint" style="margin:0 0 10px;line-height:1.5">Playbooks grow from your real work. Discovery reads your Claude Code sessions and finds where the agent got stuck: you pushed back, or it had to ask. When the same fix shows up on 2 or more days, it drafts a short playbook, tests it on 4 made-up requests, and patches it once if a test fails. A fix that fits in one line comes as a rule instead, for one playbook or for every task. Nothing goes into <code>~/.claude/skills</code> or <code>~/.claude/CLAUDE.md</code> until you click Install or Apply.</p>
      ${
        app.server
          ? `<div style="display:flex;gap:8px;align-items:center;flex-wrap:wrap"><button class="btn pri" id="pb-disc">▶ Discover now</button><button class="btn" id="pb-prune">Prune now</button><span class="hint" id="pb-last"></span></div>
      <div class="hint" id="pb-sched" style="margin:8px 0"></div><div id="pb-log"></div>`
          : `<p class="hint"><b>Start <code>ai-fact serve</code></b>: discovery needs the local server.</p>`
      }
      <input id="pb-find" placeholder="filter playbooks" style="width:100%;margin-top:8px">
      <div id="pb-lists" style="max-height:44vh;overflow:auto;margin-top:8px"></div>
      <div class="actions"><button class="btn sm" id="sk-new">or write one by hand</button></div>`;
  showForm();
  byId("cf-cancel").onclick = closeForm;
  byId("sk-new").onclick = () => openHandPlaybook({ id: uid(), name: "", desc: "", body: "", _new: true });
  const lists = byId("pb-lists");
  const sec = (title: string, rows: string[]): string =>
    rows.length ? `<div style="font-weight:700;margin:10px 0 4px">${title} · ${rows.length}</div><div class="list">${rows.join("")}</div>` : "";
  const btns = (...a: [string, string][]): string =>
    a.map(([act, label]) => `<button class="btn sm pb-act" data-a="${act}">${label}</button>`).join("");
  const row = (id: string, body: string, actions?: string): string =>
    `<div class="item" data-id="${esc(id)}" style="align-items:center;gap:10px;cursor:default"><span style="flex:1;min-width:0">${body}</span>${actions || ""}</div>`;
  const idOf = (el: Element): string => (el.closest("[data-id]") as HTMLElement).dataset.id as string;
  const filter = (): void => {
    const q = field("pb-find").value.toLowerCase();
    lists.querySelectorAll<HTMLElement>(".item:not(.pb-lib-row)").forEach((r) => {
      r.style.display = !q || r.innerText.toLowerCase().includes(q) ? "" : "none";
    });
  };
  // the library: every playbook in ~/.claude/skills, the best 50 for the box's words, a click shows one's text
  const LIB_ROWS = 50;
  let lib: Library = { total: 0, items: [] },
    installed: Draft[] = [],
    asked = 0,
    typing = 0;
  const opened = new Map<string, string>(); // each playbook whose text is open: slug -> what it shows
  const putText = (r: HTMLElement, text: string): void => {
    const next = r.nextElementSibling;
    const pre = next instanceof HTMLPreElement ? next : document.createElement("pre");
    if (pre !== next) {
      pre.className = "runlog";
      pre.style.margin = "0 14px 10px";
      r.after(pre);
    }
    pre.textContent = text; // the person's own text: never HTML
  };
  const libRow = (sl: string): HTMLElement | undefined =>
    [...(maybeId("pb-lib")?.querySelectorAll<HTMLElement>(".pb-lib-row") ?? [])].find((r) => r.dataset.slug === sl);
  const toggleText = async (sl: string): Promise<void> => {
    if (opened.delete(sl)) {
      const pre = libRow(sl)?.nextElementSibling;
      if (pre instanceof HTMLPreElement) pre.remove(); // a second click folds it away
      return;
    }
    const show = (text: string): void => {
      opened.set(sl, text);
      const r = libRow(sl); // the row on the page now: the library may have drawn its rows again meanwhile
      if (r) putText(r, text);
    };
    show("loading…");
    let text: string;
    try {
      const t = await getJSON<LibraryText>("/api/playbooks/library/read?" + query({ slug: sl }));
      text = typeof t.text === "string" ? t.text : "✕ " + (t.error || "failed");
    } catch {
      text = "✕ " + NO_SERVER;
    }
    if (opened.has(sl)) show(text); // unless it was folded away meanwhile
  };
  // a playbook from discovery: how often its mistake came back. No count: installed before this app counted them
  const seenAgain = (x: Draft): string =>
    typeof x.again !== "number" ? "" : x.again ? ` · seen again ${x.again}× since installed` : " · not seen again since installed";
  const drawLib = (): void => {
    const el = maybeId("pb-lib");
    if (!el) return;
    const rows = lib.items.map((x) => {
      const disc = installed.find((i) => i.slug === x.slug);
      return `<div class="item pb-lib-row" data-slug="${esc(x.slug)}"><span style="flex:1;min-width:0">${disc ? `<span class="nm pb-lib-open" style="cursor:pointer;text-decoration:underline">${esc(x.name)}</span> <span class="pill">from discovery</span>` : `<span class="nm">${esc(x.name)}</span>`}<br><span class="meta">${esc((x.description || "").slice(0, 120))}${disc ? ` · used ${disc.uses}× in the last 30 days${seenAgain(disc)}` : ""}</span></span></div>`;
    });
    const count = lib.total > LIB_ROWS ? `${lib.items.length} of ${lib.total} playbooks · type to find the rest` : `${lib.total} playbook${lib.total === 1 ? "" : "s"}`;
    el.innerHTML = lib.total
      ? `<div style="font-weight:700;margin:10px 0 4px">Library · ${count}</div><div class="list">${rows.join("") || '<div class="empty">No playbook matches.</div>'}</div>`
      : "";
    const empty = maybeId("pb-empty");
    if (empty) empty.style.display = lib.total ? "none" : "";
    el.querySelectorAll<HTMLElement>(".pb-lib-row").forEach((r) => {
      const sl = r.dataset.slug as string;
      r.onclick = () => void toggleText(sl);
      const text = opened.get(sl);
      if (text !== undefined) putText(r, text); // a text open before this drawing stays open
    });
    el.querySelectorAll<HTMLElement>(".pb-lib-open").forEach(
      (e) =>
        (e.onclick = (ev) => {
          ev.stopPropagation(); // its discovery page, not its text
          void openPlaybookView((e.closest(".pb-lib-row") as HTMLElement).dataset.slug as string);
        }),
    );
  };
  const findLib = async (): Promise<void> => {
    if (!app.server) return; // a static page: no library to ask
    const mine = ++asked;
    let r: Library | undefined;
    try {
      r = await getJSON<Library>("/api/playbooks/library?" + query({ q: field("pb-find").value, n: String(LIB_ROWS) }));
    } catch {
      // show the empty library
    }
    if (mine !== asked) return; // a later key's answer draws instead
    lib = r && Array.isArray(r.items) ? r : { total: 0, items: [] };
    drawLib();
  };
  const refresh = async (): Promise<void> => {
    const found = findLib(); // asked for alongside the rest
    let d = EMPTY;
    if (app.server) {
      try {
        d = await getJSON<PlaybooksOverview>("/api/playbooks");
      } catch {
        // show the empty lists
      }
    }
    installed = d.installed || [];
    const ld = (d.last || {}).discover,
      lastEl = maybeId("pb-last"),
      sc = maybeId("pb-sched");
    if (lastEl)
      lastEl.textContent = ld ? `Last discovery ${pbWhen(ld.at)}: ${ld.moments} new stuck moments, ${ld.drafts} drafts, $${ld.cost}.` : "Not run yet.";
    if (sc) {
      const on = Object.keys(JOBS).every((j) => (d.schedule || {})[j] === "on");
      sc.innerHTML = on
        ? "✓ Runs by itself: discovery every day at 9:00 AM, pruning on the 1st of each month."
        : `Runs by itself once the schedule is on: discovery every day at 9:00 AM, pruning on the 1st of each month. <button class="btn sm" id="pb-on">Turn on schedule</button>`;
      const b = maybeId("pb-on");
      if (b) b.onclick = () => void schedule();
    }
    const open = (x: { slug: string }): string =>
      `<span class="nm pb-open" style="cursor:pointer;text-decoration:underline">${esc(x.slug)}</span>`;
    const every = (r: Rule): boolean => r.where === "every task";
    const where = (r: Rule): string => (every(r) ? "every task, in CLAUDE.md" : (d.skills || []).find((s) => s.slug === r.where)?.name || r.where);
    const last = (days: string[]): string => days.reduce((a, b) => (b > a ? b : a), "");
    lists.innerHTML =
      sec(
        "Changes from team meetings",
        d.proposals
          .filter((p) => p.action === "learn")
          .map((p) =>
            row(
              p.id,
              `<span class="nm">${esc(p.targets[0])}</span>${p.new ? ' <span class="pill">new playbook</span>' : ""} <span class="meta">· from ${esc(p.from)}</span><br><span class="meta">${esc(p.reason)}</span>
          <details><summary class="meta" style="cursor:pointer">what they said, and the change</summary>${(p.talk || []).map(([who, t]) => `<div class="meta" style="margin:4px 0"><b>${esc(who)}</b>: ${esc(t)}</div>`).join("")}${diffHtml(p.diff)}</details>`,
              btns(["apply", "Approve"], ["dismiss", "Dismiss"]),
            ),
          ),
      ) +
        sec(
          "Drafts waiting for you",
          d.drafts.map((x) =>
            row(
              x.slug,
              `${open(x)} <span class="pill">${esc(x.status)}</span><br><span class="meta">${esc(x.stuck)}</span><br><span class="meta">seen ${x.seen}× ${x.days ? `on ${x.days} days` : `in ${x.sessions} sessions`} · tests ${x.pass}/${x.total} pass${x.patched ? " after one patch" : ""}</span>`,
              btns(["install", "Install"], ["discard", "Discard"]),
            ),
          ),
        ) +
        sec(
          "Rules waiting for you",
          (d.rules || []).map((r) =>
            row(
              r.id,
              `<span class="nm">${esc(r.rule)}</span><br><span class="meta">${esc(where(r))} · seen ${r.ids.length}× on ${r.days} days</span><br><span class="meta">${esc(r.example || "")}</span><br><span class="hint">${every(r) ? "Apply adds this line to ~/.claude/CLAUDE.md, which Claude Code reads on every task." : "Apply adds this line to that playbook, under Learned from runs."}</span>`,
              btns(["apply-rule", "Apply"], ["dismiss-rule", "Dismiss"]),
            ),
          ),
        ) +
        sec(
          "Rules in use",
          (d.rules_in_use || []).map((r) => {
            const again = r.again || [];
            return row(
              r.id,
              `<span class="nm">${esc(r.rule)}</span><br><span class="meta">${esc(where(r))} · applied ${esc((r.applied_at || "").slice(0, 10))} · ${again.length ? `seen again ${again.length}× since, last ${esc(last(again))}` : "not seen again since"}</span>`,
              every(r) ? btns(["remove-rule", "Remove"]) : "", // a playbook's rule is a line in that playbook: no Remove here
            );
          }),
        ) +
        sec(
          "Words for the glossary",
          d.terms.map((t) =>
            row(
              t.id,
              `<span class="nm">${esc(t.term)}</span> means ${esc(t.means)}<br><span class="meta">${esc(t.stuck)} · seen ${t.ids.length}×</span>`,
              btns(["add-term", "Add"], ["drop-term", "Drop"]),
            ),
          ),
        ) +
        sec(
          "Pruning suggestions",
          d.proposals
            .filter((p) => p.action !== "learn")
            .map((p) =>
              row(
                p.id,
                `<span class="nm">${esc(p.action)}: ${esc(p.targets.join(" + "))}</span><br><span class="meta">${esc(p.reason)}</span>`,
                btns(["apply", "Apply"], ["dismiss", "Dismiss"]),
              ),
            ),
        ) +
        sec(
          "Written by hand",
          (state.skills || []).map(
            (sk) =>
              `<div class="item pb-hand" data-hid="${sk.id}"><span><span class="nm">${esc(sk.name || "Untitled")}</span><br><span class="meta">${esc((sk.desc || "").slice(0, 90))}</span></span></div>`,
          ),
        ) || `<div class="empty" id="pb-empty">No playbooks yet.${app.server ? " Click ▶ Discover now." : ""}</div>`;
    lists.insertAdjacentHTML("afterbegin", '<div id="pb-lib"></div>'); // the library, above the rest
    drawLib();
    const t = maybeId("pb-title");
    if (t && d.skills) t.textContent = `Playbooks · ${d.skills.length} installed · ${d.drafts.length} drafts`;
    const disc = maybeId<HTMLButtonElement>("pb-disc"),
      pr = maybeId<HTMLButtonElement>("pb-prune");
    if (disc && pr) {
      disc.disabled = pr.disabled = !!d.running;
      disc.textContent = d.running ? "▶ Running: the log is in the corner" : "▶ Discover now";
    }
    filter();
    lists.querySelectorAll(".pb-open").forEach((e) => ((e as HTMLElement).onclick = () => void openPlaybookView(idOf(e))));
    lists.querySelectorAll<HTMLElement>(".pb-hand").forEach(
      (e) =>
        (e.onclick = () => {
          const sk = state.skills.find((x) => x.id === e.dataset.hid);
          if (sk) openHandPlaybook(sk);
        }),
    );
    lists.querySelectorAll<HTMLElement>(".pb-act").forEach(
      (b) =>
        (b.onclick = async () => {
          const r = await post<Reply>("/api/playbooks/act", { action: b.dataset.a, id: idOf(b) });
          if (!r.ok) {
            toast("✕ " + (r.error || "failed"));
            return;
          }
          toast(
            ({ install: "installed to ~/.claude/skills", "add-term": "added to the team-terms playbook", "apply-rule": "rule applied", "remove-rule": "rule removed" } as Record<string, string>)[
              b.dataset.a as string
            ] || "done",
          );
          void refresh();
          hudReview();
        }),
    );
    await found;
  };
  byId("pb-find").oninput = () => {
    filter();
    clearTimeout(typing);
    typing = window.setTimeout(() => void findLib(), 250); // the library asks once the typing stops
  };
  const run = async (sl: string): Promise<void> => {
    const out = byId("pb-log");
    out.innerHTML = "";
    byId<HTMLButtonElement>("pb-disc").disabled = byId<HTMLButtonElement>("pb-prune").disabled = true; // no double start
    try {
      const r = await post<Reply>("/api/install", { slug: sl, files: [], run: { kind: "pipeline", job: JOBS[sl][0], model: "opus", tools: [] } });
      if (!r.ok) {
        fail(out, r);
        return refresh();
      }
      const rr = await post<Reply>("/api/run", { slug: sl });
      if (!rr.ok) {
        fail(out, rr);
        return refresh();
      }
      dockWatch(sl);
      void refresh();
    } catch {
      out.innerHTML = `<span class="hint">✕ ${NO_SERVER}</span>`;
    }
  };
  ui.pbRefresh = () => {
    if (document.body.contains(lists)) void refresh();
  }; // the corner log calls it when the run ends
  const schedule = async (): Promise<void> => {
    const out = byId("pb-log"),
      cmds: string[] = [];
    for (const [sl, [job, freq]] of Object.entries(JOBS)) {
      const r = await post<Reply>("/api/install", {
        slug: sl,
        files: [{ path: `~/Library/LaunchAgents/com.local.${sl}.plist`, content: genPlist({ name: sl, freq, time: "09:00" }) }],
        run: { kind: "pipeline", job, model: "opus", tools: [] },
      });
      if (!r.ok) return fail(out, r);
      cmds.push(`launchctl load ~/Library/LaunchAgents/com.local.${sl}.plist`);
    }
    out.innerHTML = `<div class="hint">Schedule files written. This app never turns a schedule on by itself, so run these 2 commands in Terminal:</div><pre class="runlog">${esc(cmds.join("\n"))}</pre><button class="btn sm" id="pb-copy">Copy</button>`;
    byId("pb-copy").onclick = () => {
      void navigator.clipboard.writeText(cmds.join("\n"));
      toast("copied");
    };
  };
  if (app.server) {
    byId("pb-disc").onclick = () => void run("playbook-miner");
    byId("pb-prune").onclick = () => void run("playbook-pruner");
  }
  await refresh();
}

// One draft or installed playbook: its SKILL.md, its tests, and the real moments it came from.
async function openPlaybookView(sl: string): Promise<void> {
  let d: PlaybookView;
  try {
    d = await getJSON<PlaybookView>("/api/playbooks/view?" + query({ slug: sl }));
  } catch {
    toast("need the local server");
    return;
  }
  if (d.error) {
    toast(d.error);
    return;
  }
  const m = d.meta,
    ok = m.tests.filter((t) => t.pass).length;
  card().innerHTML = `<div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:6px"><button class="btn sm" id="pop-back">← Playbooks</button><button class="btn sm" id="cf-cancel">✕</button></div>
      <b style="font-size:16px">${esc(sl)}</b> <span class="pill">${esc(m.status)}</span>
      <p class="hint" style="margin:4px 0 8px">${esc(m.stuck)}</p>
      <div style="max-height:60vh;overflow:auto">
        <label>The playbook</label><pre class="runlog">${esc(d.skill)}</pre>
        <label>Tests: ${ok} of ${m.tests.length} pass${m.patched ? " after one patch" : ""}</label>
        <div class="list">${m.tests.map((t) => `<div class="item" style="display:block;cursor:default"><b>${t.pass ? "✓" : "✕"}</b> ${esc(t.request)}<br><span class="meta">must: ${esc(t.must)}</span><br><span class="meta">judge: ${esc(t.why)}</span><details><summary class="meta">the agent's plan</summary><pre class="runlog">${esc(t.plan)}</pre></details></div>`).join("")}</div>
        <label>Where it came from: ${d.moments.length} moments in ${m.sessions} sessions</label>
        <div class="list">${d.moments.map((x) => `<div class="item" style="display:block;cursor:default"><span class="meta">${pbWhen(x.at)} · ${x.kind === "asked" ? "the agent had to ask" : "you pushed back"}</span><br><b>agent:</b> ${esc(x.agent.slice(-300))}<br><b>you:</b> ${esc(x.person.slice(0, 300))}</div>`).join("")}</div>
      </div>
      <div class="actions">${m.status === "installed" ? "" : `<button class="btn pri" id="pv-install">Install</button><button class="btn" id="pv-discard">Discard</button>`}</div>`;
  showForm();
  byId("pop-back").onclick = () => void openPlaybooks();
  byId("cf-cancel").onclick = closeForm;
  (
    [
      ["pv-install", "install"],
      ["pv-discard", "discard"],
    ] as const
  ).forEach(([id, action]) => {
    const b = maybeId(id);
    if (b)
      b.onclick = async () => {
        const r = await post<Reply>("/api/playbooks/act", { action, id: sl });
        toast(r.ok ? (action === "install" ? "installed to ~/.claude/skills" : "discarded") : "✕ " + (r.error || "failed"));
        if (r.ok) void openPlaybooks();
      };
  });
}

// ▶ a playbook written by hand here: (re)install it, then run it with the live log.
async function playSkill(sk: HandSkill, ctx: string, out: HTMLElement): Promise<void> {
  const sl = slug(sk.name),
    key = ticketKey(ctx);
  out.innerHTML = '<span class="hint">starting…</span>';
  try {
    const run = {
      skillPath: `~/.claude/skills/${sl}/SKILL.md`,
      model: "opus",
      tools: connectorTools(),
      kind: "playbook",
      prompt: "Do this job now. Follow the skill.",
    };
    const r = await post<Reply>("/api/install", { slug: sl, files: [{ path: run.skillPath, content: genPlaybook(sk) }], run });
    if (!r.ok) {
      out.innerHTML = '<span class="hint">✕ ' + esc(r.error || "install failed") + "</span>";
      return;
    }
    const since = Date.now(),
      rr = await post<Reply>("/api/run", { slug: sl, key, context: ctx || "" });
    if (!rr.ok) {
      out.innerHTML = '<span class="hint">✕ ' + esc(rr.error || "run failed") + "</span>";
      return;
    }
    liveLog(out, sl, key, since); // a run with a ticket logs to its own file
  } catch {
    out.innerHTML = `<span class="hint">✕ ${NO_SERVER}</span>`;
  }
}

function openHandPlaybook(sk: HandSkill): void {
  const where = (): string =>
    `Installs to <code>~/.claude/skills/${slug(sk.name || "name")}/SKILL.md</code> — the agent session auto-loads it.`;
  card().innerHTML = `<div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:6px"><button class="btn sm" id="pop-back">← Playbooks</button><button class="btn sm" id="cf-cancel">✕</button></div>
      <b style="font-size:16px">${sk._new ? "+ New playbook" : "Edit playbook"}</b>
      <label>Name</label><input id="sk-name" value="${esc(sk.name || "")}" placeholder="e.g. Triage a bug ticket">
      <label>Description — when the agent should reach for it (Claude matches on this)</label><input id="sk-desc" value="${esc(sk.desc || "")}" placeholder="one line">
      <label>The playbook — steps, edge cases, what 'done' looks like</label><textarea id="sk-body" style="min-height:150px" placeholder="1) Read the ticket and pin the service + window.  2) Reproduce.  3) ...   Verify: a failing test that now passes.">${esc(sk.body || "")}</textarea>
      <p class="hint" id="sk-path" style="margin:8px 0 0">${where()}</p>
      ${app.server ? `<label>Run it on (optional — a ticket or context)</label><input id="sk-arg" placeholder="e.g. PROJ-1234 (or leave blank)">` : ""}
      <div class="actions"><button class="btn pri" id="sk-save">${sk._new ? "Create" : "Save"}</button>${app.server ? `<button class="btn" id="sk-install">Install</button><button class="btn pri" id="sk-run">▶ Run now</button>` : ""}${sk._new ? "" : `<button class="btn danger" id="sk-del">Delete</button>`}<button class="btn" id="cf-cancel2">Cancel</button></div>
      <div id="sk-out" style="margin-top:8px"></div>`;
  showForm();
  const sync = (): void => {
    sk.name = field("sk-name").value;
    sk.desc = field("sk-desc").value;
    sk.body = field("sk-body").value;
    byId("sk-path").innerHTML = where();
  };
  ["sk-name", "sk-desc", "sk-body"].forEach((id) => byId(id).addEventListener("input", sync));
  byId("pop-back").onclick = () => void openPlaybooks();
  byId("cf-cancel").onclick = closeForm;
  byId("cf-cancel2").onclick = closeForm;
  const del = maybeId("sk-del");
  if (del)
    del.onclick = () => {
      state.skills = state.skills.filter((x) => x.id !== sk.id);
      save();
      void openPlaybooks();
    };
  const keep = (): void => {
    if (sk._new) {
      delete sk._new;
      if (!state.skills.some((x) => x.id === sk.id)) state.skills.push(sk);
    }
  };
  byId("sk-save").onclick = () => {
    sync();
    if (!(sk.name || "").trim()) sk.name = "playbook";
    keep();
    save();
    void openPlaybooks();
  };
  const out = byId("sk-out");
  const runb = maybeId("sk-run");
  if (runb)
    runb.onclick = () => {
      sync();
      if (!(sk.name || "").trim()) {
        out.innerHTML = '<span class="hint">name it first</span>';
        return;
      }
      keep();
      save();
      void playSkill(sk, (maybeId<HTMLInputElement>("sk-arg")?.value || "").trim(), out);
    };
  const inst = maybeId("sk-install");
  if (inst)
    inst.onclick = async () => {
      sync();
      if (!(sk.name || "").trim()) {
        out.innerHTML = `<span class="hint">name it first</span>`;
        return;
      }
      out.textContent = "installing…";
      const sl = slug(sk.name);
      try {
        const r = await post<Reply>("/api/install", { slug: sl, files: [{ path: `~/.claude/skills/${sl}/SKILL.md`, content: genPlaybook(sk) }] });
        out.innerHTML = r.ok
          ? `<span class="hint">✓ installed to ~/.claude/skills/${sl}/SKILL.md — any Claude Code session picks it up.</span>`
          : `<span class="hint">✕ ${esc(r.error || "failed")}</span>`;
        keep();
        save();
      } catch {
        out.innerHTML = `<span class="hint">✕ ${NO_SERVER}</span>`;
      }
    };
}
