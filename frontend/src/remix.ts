// "Use this style" on a share page (/w/<token>): the visitor's first project carries the shared video's measured
// style, never its footage. Signed out, we remember the link here, they sign up (the owner's invite code rides
// along), and App calls resumeRemix once the account is fully set up.
import { api } from "./api";

const KEY = "sekt-remix";
const MAX_AGE = 3 * 24 * 3600 * 1000; // same window the server uses to credit the sharer
export const REMIX_EVENT = "sekt:remix";

export function stashRemix(token: string): void {
  try { localStorage.setItem(KEY, JSON.stringify({ token, ts: Date.now() })); } catch { /* storage blocked */ }
}

function take(): string | null {
  try {
    const raw = localStorage.getItem(KEY);
    if (!raw) return null;
    localStorage.removeItem(KEY); // exactly once
    const { token, ts } = JSON.parse(raw) as { token: string; ts: number };
    return token && Date.now() - ts < MAX_AGE ? token : null;
  } catch {
    return null;
  }
}

let busy = false;

export async function resumeRemix(nav: (path: string) => void, toast?: (msg: string, kind?: "info" | "error" | "ok") => void): Promise<void> {
  if (busy) return;
  const token = take();
  if (!token) return;
  busy = true;
  try {
    const { project_id } = await api<{ project_id: string }>(`/api/share/${encodeURIComponent(token)}/remix`, { method: "POST" });
    toast?.("Style copied. Add your own clips and I'll edit them the same way.", "ok");
    nav(`/p/${project_id}`);
  } catch (e: any) {
    toast?.(e?.message || "We couldn't copy that style. Try the link again.", "error");
  } finally {
    busy = false;
  }
}
