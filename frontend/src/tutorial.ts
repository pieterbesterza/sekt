import { api } from "./api";

export type TutorialState = "active" | "done" | "skipped";

/** Saved on the account, so the guide follows people between the website and the app. */
export const saveTutorial = (tutorial: TutorialState) =>
  api<{ user: any }>("/api/settings", { method: "PATCH", body: { tutorial } });

/** Start (or restart) the guide in a fresh project. Returns where to go. */
export async function startTutorial(): Promise<string> {
  await saveTutorial("active");
  const p = await api<{ id: string }>("/api/projects", { body: { name: "My first video" } });
  return `/p/${p.id}`;
}
