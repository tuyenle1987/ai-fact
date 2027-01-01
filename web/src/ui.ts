// Which screen is showing and what it holds: the two 3D scenes, the selection, and the timers that poll.
import type { CityApi } from "./city";
import type { FactoryApi } from "./factory";

export type Tab = "city" | "factory";

export const ui = {
  tab: "city" as Tab,
  selExp: null as string | null, // what Export & run shows
  selFac: null as string | null, // the building the factory screen shows
  cityApi: null as CityApi | null,
  factoryApi: null as FactoryApi | null,
  logTimer: null as number | null, // the one live log (ponytail: one at a time)
  dockTimer: undefined as number | undefined, // the log in the corner
  pbRefresh: null as (() => void) | null, // the Playbooks pop-up, refreshed when the corner's run ends
  paint: (): void => {},
};

export function goTab(t: Tab): void {
  ui.tab = t;
  ui.paint();
}

export function stopLiveLog(): void {
  if (ui.logTimer) clearInterval(ui.logTimer);
  ui.logTimer = null;
}
