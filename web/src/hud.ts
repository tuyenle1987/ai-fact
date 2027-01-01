/* ---------- usage bars: the meters from Claude Code's /usage, the same numbers as its usage panel ---------- */
// Like a game: each bar is what's LEFT of that limit and drains as Claude Code is used; the text is /usage's own number.
import { getJSON } from "./api";
import { esc, maybeId } from "./helpers";
import { app } from "./state";
import type { PlaybooksOverview, Usage } from "./types";

let mana: Usage | null = null;
const MANA_LOOK: Record<string, [string, string]> = {
  "Current session": ["✦", "#1d4ed8,#7dd3fc"],
  "Current week (all models)": ["♥", "#b91c1c,#f87171"],
};

export function manaHTML(): string {
  const ms = mana?.meters || [];
  if (!mana || !ms.length) return "";
  const at = new Date(Number(mana.checked) * 1000).toLocaleTimeString([], { hour: "numeric", minute: "2-digit" });
  return (
    ms
      .map((m) => {
        const [icon, c] = MANA_LOOK[m.label] || ["◆", "#a16207,#facc15"],
          left = Math.max(0, 100 - m.used);
        return `<div class="mana-row${left < 20 ? " low" : ""}"><span style="width:12px;text-align:center;color:${c.split(",")[1]}">${icon}</span><span class="mana-bar"><span style="width:${left}%;background:linear-gradient(90deg,${c})"></span></span><b>${m.used}% used</b><div class="mana-sub">${esc(m.label)}${m.resets ? " · " + esc(m.resets) : ""}</div></div>`;
      })
      .join("") + `<div class="mana-sub" style="padding:2px 0 0">from Claude Code's /usage · read at ${at}</div>`
  );
}

function paintMana(): void {
  const h = manaHTML();
  document.querySelectorAll(".mana-bars").forEach((el) => {
    if (el.innerHTML !== h) el.innerHTML = h;
  });
}

export async function pollMana(): Promise<void> {
  try {
    mana = await getJSON<Usage>("/api/usage");
  } catch {
    // keep the last meters
  }
  paintMana();
}

// on paint, after Approve / Dismiss, and every minute
export function hudReview(): void {
  if (!app.server) return;
  getJSON<PlaybooksOverview>("/api/playbooks")
    .then((d) => {
      const n = (d.proposals || []).filter((p) => p.action === "learn").length,
        el = maybeId("hud-review");
      if (el) el.textContent = n ? `✋ ${n} playbook change${n > 1 ? "s" : ""} wait${n > 1 ? "" : "s"} for your OK` : "";
    })
    .catch(() => {});
}
