// "Try before you sign up": a visitor can pick clips and write a prompt on the landing page before they have an
// account. We stash the clips + prompt here, then — once the account is fully set up (verified + terms accepted) —
// create their first project, hand the clips to the editor and drop them in with the prompt already waiting.
//
// The stash is durable (IndexedDB): it survives the full-page redirect that Google sign-in does on phones, and the
// verify-email / consent screens a new account passes through. The prompt is carried into the editor in memory via
// setDraft/takeDraft; the clips reuse the existing handoff channel.
import { api } from "./api";
import { handOff } from "./handoff";

// fired by the landing "try" surface once clips are stashed; App opens the sign-up popup (or resumes if already in)
export const AUTH_EVENT = "sekt:auth";

const DB = "sekt-start";
const STORE = "start";
const KEY = "pending";

type StartData = { files: File[]; prompt: string; ts: number };

function open(): Promise<IDBDatabase> {
  return new Promise((resolve, reject) => {
    const r = indexedDB.open(DB, 1);
    r.onupgradeneeded = () => r.result.createObjectStore(STORE);
    r.onsuccess = () => resolve(r.result);
    r.onerror = () => reject(r.error);
  });
}

/** Keep the picked clips + prompt until the account is ready. Fails quietly (private mode blocks IndexedDB): the
 *  sign-up still works, we just can't auto-resume into the editor. */
export async function stashStart(files: File[], prompt: string): Promise<void> {
  try {
    const db = await open();
    await new Promise<void>((resolve, reject) => {
      const tx = db.transaction(STORE, "readwrite");
      tx.objectStore(STORE).put({ files, prompt, ts: Date.now() } as StartData, KEY);
      tx.oncomplete = () => resolve();
      tx.onerror = () => reject(tx.error);
    });
    db.close();
  } catch {
    /* ignore: resume is a nice-to-have, not required for sign-up */
  }
}

async function readStart(): Promise<StartData | null> {
  try {
    const db = await open();
    const data = await new Promise<StartData | null>((resolve, reject) => {
      const tx = db.transaction(STORE, "readonly");
      const req = tx.objectStore(STORE).get(KEY);
      req.onsuccess = () => resolve((req.result as StartData) ?? null);
      req.onerror = () => reject(req.error);
    });
    db.close();
    return data;
  } catch {
    return null;
  }
}

async function clearStart(): Promise<void> {
  try {
    const db = await open();
    await new Promise<void>((resolve) => {
      const tx = db.transaction(STORE, "readwrite");
      tx.objectStore(STORE).delete(KEY);
      tx.oncomplete = () => resolve();
      tx.onerror = () => resolve();
    });
    db.close();
  } catch {
    /* ignore */
  }
}

// the prompt the visitor typed, carried into the editor the resume opens (kept in memory only)
const drafts = new Map<string, string>();
/** Puts a prompt in a project's composer for when its editor opens (used by the advent calendar's video ideas). */
export function putDraft(projectId: string, prompt: string): void {
  drafts.set(projectId, prompt);
}
export function takeDraft(projectId: string): string | null {
  const d = drafts.get(projectId) ?? null;
  drafts.delete(projectId);
  return d;
}

let resuming = false;
/** Called once the account is fully set up. If a "try before you sign up" stash is waiting, turn it into a real
 *  project with the clips uploading and the prompt ready, and open its editor. A no-op when nothing is stashed. */
export async function resumeStart(nav: (path: string) => void, toast?: (msg: string, kind?: "info" | "error" | "ok") => void): Promise<void> {
  if (resuming) return;
  resuming = true;
  try {
    const data = await readStart();
    if (!data?.files?.length) return;
    await clearStart(); // take it exactly once; a failure below just means they re-upload from the dashboard
    try {
      const { id } = await api<{ id: string }>("/api/projects", { body: { name: "My first video", style: null } });
      handOff(id, data.files);
      if (data.prompt?.trim()) drafts.set(id, data.prompt.trim());
      nav(`/p/${id}`);
    } catch (e: any) {
      toast?.(e?.message || "We couldn't start your project. Your clips are safe—add them from your dashboard.", "error");
    }
  } finally {
    resuming = false;
  }
}
