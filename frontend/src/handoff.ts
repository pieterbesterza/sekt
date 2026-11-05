// Files picked before a project's editor opens (the app's "New video" button, Share to SEKT): handed to the editor,
// which takes them through the usual rights check and upload queue. Kept in memory only.
import type { Uploadable } from "./native";

const waiting = new Map<string, Uploadable[]>();

export const HANDOFF_EVENT = "sekt:handoff";

export function handOff(projectId: string, files: Uploadable[]) {
  waiting.set(projectId, files);
  window.dispatchEvent(new CustomEvent(HANDOFF_EVENT, { detail: projectId })); // that project may already be open
}

export function takeHandoff(projectId: string): Uploadable[] | null {
  const files = waiting.get(projectId) ?? null;
  waiting.delete(projectId);
  return files;
}
