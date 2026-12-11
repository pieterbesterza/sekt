// SEKT Advent: the calendar's state, shared by the sidebar badge, the dashboard banner and the /advent page.
// The server decides the season (backend/app/advent.py); the person can turn the decorations off on this device.
import { useEffect, useSyncExternalStore } from "react";
import { api } from "../api";

export type Gift = {
  kind: "credits" | "idea" | "tip" | "eve" | "christmas"; title: string; body: string; prompt: string | null;
  credits: number; credits_given?: number; on_day?: boolean; note?: "late" | "not_eligible" | "sold_out" | null;
};
export type Door = { day: number; state: "locked" | "today" | "late" | "opened"; gift?: Gift };
export type Calendar = {
  year: number; phase: "off" | "before" | "open" | "after"; day: number; days_to_go: number; theme: boolean;
  doors: Door[]; opened: number; on_time: number; eligible: boolean; eve_credits: number; max_credits: number;
  credits_won: number;
};

const tz = () => -new Date().getTimezoneOffset(); // minutes east of UTC: each door opens on the person's own date
let cal: Calendar | null = null;
let pending: Promise<void> | null = null;
const subs = new Set<() => void>();
const emit = () => subs.forEach((f) => f());
const set = (c: Calendar) => { cal = c; emit(); };
const subscribe = (f: () => void) => { subs.add(f); return () => { subs.delete(f); }; };

const today = () => new Date().toDateString();
let loadedOn = "";

export function loadAdvent(force = false): Promise<void> {
  if (pending && !force) return pending;
  loadedOn = today();
  pending = api<Calendar>(`/api/advent?tz=${tz()}`).then(set).catch(() => { pending = null; });
  return pending;
}

// a tab left open overnight picks up the new day's door when the person comes back to it
if (typeof document !== "undefined") {
  document.addEventListener("visibilitychange", () => {
    if (document.visibilityState === "visible" && loadedOn && loadedOn !== today()) loadAdvent(true);
  });
}

export async function openDoor(day: number) {
  const r = await api<{ door: Door; first: boolean; calendar: Calendar }>(`/api/advent/${day}/open?tz=${tz()}`, { method: "POST" });
  set(r.calendar);
  return r;
}

/** The calendar, loaded once per visit (null until it arrives, or when the server has no advent). */
export function useAdvent(): Calendar | null {
  const c = useSyncExternalStore(subscribe, () => cal);
  useEffect(() => { loadAdvent(); }, []);
  return c;
}

const OFF_KEY = "sekt-holiday-off";
let off = (() => { try { return localStorage.getItem(OFF_KEY) === "1"; } catch { return false; } })();
export function setDecorations(on: boolean) {
  off = !on;
  try { on ? localStorage.removeItem(OFF_KEY) : localStorage.setItem(OFF_KEY, "1"); } catch { /* per-device nicety */ }
  emit();
}

/** Whether it's the season and the person hasn't switched the snow and lights off. */
export function useHoliday(): { season: boolean; decorations: boolean; cal: Calendar | null } {
  const c = useAdvent();
  const isOff = useSyncExternalStore(subscribe, () => off);
  const season = !!c?.theme;
  return { season, decorations: season && !isOff, cal: c };
}

/** The door waiting today, if any. */
export const todaysDoor = (c: Calendar | null) => c?.doors.find((d) => d.state === "today") ?? null;
