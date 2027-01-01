// The one pop-up card over the city that every Main Hall pop-up draws into.
import { byId } from "../helpers";
import { stopLiveLog } from "../ui";

export const NARROW = "min(460px,92%)"; // Tasks / Export / How it runs widen the card; closing puts it back
export const WIDE = "min(640px,94%)";

export const card = (): HTMLElement => byId("city-form-card");

export function hideMenu(): void {
  byId("city-menu").style.display = "none";
}

export function showForm(): void {
  byId("city-form").style.display = "flex";
}

export function closeForm(): void {
  byId("city-form").style.display = "none";
  const c = card();
  c.style.width = NARROW;
  c.dataset.task = "";
  stopLiveLog();
}
