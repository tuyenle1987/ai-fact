/* ---------- the models and effort levels an agent can pick ---------- */
// Each id was accepted by `claude -p --model <id>` on 2026-12-31. Effort levels per model are from
// Anthropic's model docs. ponytail: a fixed list, add a row when a model ships.
import type { Agent } from "./types";

type ModelRow = [id: string, label: string, efforts: string[]];

const ALL5 = ["low", "medium", "high", "xhigh", "max"];
export const MODELS: [group: string, models: ModelRow[]][] = [
  [
    "Always the newest",
    [
      ["fable", "Fable · newest", ALL5],
      ["opus", "Opus · newest", ALL5],
      ["sonnet", "Sonnet · newest", ALL5],
      ["haiku", "Haiku · newest", ALL5],
    ],
  ],
  [
    "Fable",
    [
      ["claude-fable-5-2", "Fable 5.2", ALL5],
      ["claude-fable-5-1", "Fable 5.1", ALL5],
      ["claude-fable-5", "Fable 5", ALL5],
    ],
  ],
  [
    "Opus",
    [
      ["claude-opus-5-5", "Opus 5.5", ALL5],
      ["claude-opus-5", "Opus 5", ALL5],
      ["claude-opus-4-8", "Opus 4.8", ALL5],
      ["claude-opus-4-7", "Opus 4.7", ALL5],
      ["claude-opus-4-6", "Opus 4.6", ["low", "medium", "high", "max"]],
      ["claude-opus-4-5", "Opus 4.5", ["low", "medium", "high"]],
    ],
  ],
  [
    "Sonnet",
    [
      ["claude-sonnet-5-5", "Sonnet 5.5", ALL5],
      ["claude-sonnet-5", "Sonnet 5", ALL5],
      ["claude-sonnet-4-6", "Sonnet 4.6", ["low", "medium", "high", "max"]],
    ],
  ],
  [
    "Haiku",
    [
      ["claude-haiku-5-5", "Haiku 5.5", ALL5],
      ["claude-haiku-4-5", "Haiku 4.5", []],
    ],
  ],
];
const MODEL: Record<string, { label: string; eff: string[] }> = Object.fromEntries(
  MODELS.flatMap(([, ms]) => ms.map(([id, label, eff]) => [id, { label, eff }])),
);

export const modelOpts = (sel: string | undefined): string =>
  MODELS.map(
    ([g, ms]) =>
      `<optgroup label="${g}">${ms.map(([id, l]) => `<option value="${id}" ${id === (sel || "opus") ? "selected" : ""}>${l}</option>`).join("")}</optgroup>`,
  ).join("");

// the agent's effort if its model takes it, else the nearest lower level it takes; "" when the model has no effort setting
export function effortFor(model: string | undefined, eff: string | undefined): string {
  const L = (MODEL[model || "opus"] || { eff: ALL5 }).eff;
  for (let i = ALL5.indexOf(eff || "medium"); i >= 0; i--) if (L.includes(ALL5[i])) return ALL5[i];
  return L[0] || "";
}

export const effortOpts = (model: string | undefined, eff: string | undefined): string => {
  const L = (MODEL[model || "opus"] || { eff: ALL5 }).eff,
    e = effortFor(model, eff);
  return L.length
    ? L.map((x) => `<option ${x === e ? "selected" : ""}>${x}</option>`).join("")
    : `<option value="">this model has no effort setting</option>`;
};

export const modelLine = (a: Agent): string => {
  const e = effortFor(a.model, a.effort);
  return `${(MODEL[a.model || "opus"] || { label: a.model }).label} · ${e ? "effort " + e : "no effort setting"}`;
};
