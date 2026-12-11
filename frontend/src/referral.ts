/**
 * Invite links: sektvideo.com/?ref=CODE. The code is kept for 30 days in this browser (never sent anywhere until
 * the person has an account) and claimed once they're signed in, verified and past the terms.
 */
import { api } from "./api";
import { PUBLIC_ORIGIN } from "./native";

const KEY = "sekt-ref";
const DAYS = 30;
const VALID = /^[A-HJ-NP-Z2-9]{6,12}$/; // the server's alphabet: no 0/O or 1/I

/** Keep the ?ref= code from the address bar, then take it out of the URL. Call once, before routing. */
export function captureReferral(): void {
  try {
    const url = new URL(window.location.href);
    const code = (url.searchParams.get("ref") || "").trim().toUpperCase();
    if (!code) return;
    if (VALID.test(code)) {
      const known = pending() === code; // same link opened again in this browser: count the visit once
      localStorage.setItem(KEY, JSON.stringify({ code, at: Date.now() }));
      if (!known) api("/api/referrals/visit", { body: { code } }).catch(() => { /* a lost count never blocks the page */ });
    }
    url.searchParams.delete("ref");
    history.replaceState(history.state, "", url.pathname + url.search + url.hash);
  } catch {
    /* storage blocked: the invite just doesn't count */
  }
}

function pending(): string | null {
  try {
    const raw = localStorage.getItem(KEY);
    if (!raw) return null;
    const { code, at } = JSON.parse(raw);
    if (!VALID.test(code) || Date.now() - at > DAYS * 864e5) { localStorage.removeItem(KEY); return null; }
    return code;
  } catch {
    return null;
  }
}

let inFlight = false;

/** Claim a saved invite for the signed-in user. Returns the credits granted, or 0. */
export async function claimReferral(): Promise<number> {
  const code = pending();
  if (!code || inFlight) return 0;
  inFlight = true;
  try {
    const r = await api<{ credits: number }>("/api/referrals/claim", { body: { code } });
    localStorage.removeItem(KEY);
    return r.credits;
  } catch (e: any) {
    // a definite "no" (bad code, own link, already joined, not eligible) is final; anything else retries next visit
    if (e?.status && e.status >= 400 && e.status < 500 && e.status !== 429) localStorage.removeItem(KEY);
    return 0;
  } finally {
    inFlight = false;
  }
}

export function inviteLink(code: string): string {
  return `${PUBLIC_ORIGIN}/?ref=${code}`;
}
