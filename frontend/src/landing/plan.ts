/** Reads a request the way SEKT's instant edits do (length, shape, music, captions, look) so the landing page can
 *  show the plan it would act on. Pure and small: the real editor does far more once the footage is analysed. */
export type Aspect = "9:16" | "16:9" | "1:1" | "4:5";
export type Plan = { aspect: Aspect; lines: string[] };

const LOOKS: [RegExp, string][] = [
  [/teal|orange|blockbuster/, "Teal & orange look"],
  [/warm|golden|sunset/, "Warm, golden colour"],
  [/moody|dark|cinematic/, "Moody, cinematic colour"],
  [/vintage|film|retro/, "Faded film look"],
  [/black and white|b&w|mono/, "Black and white"],
];

export function readRequest(text: string): Plan {
  const t = text.toLowerCase();
  const lines: string[] = [];
  let aspect: Aspect = "9:16";

  const len = t.match(/(\d+(?:\.\d+)?)\s*-?\s*(s\b|sec|second|min|minute)/);
  if (len) {
    const secs = Math.round(parseFloat(len[1]) * (len[2].startsWith("m") ? 60 : 1));
    if (secs > 0 && secs <= 600) lines.push(`Length ${Math.floor(secs / 60)}:${String(secs % 60).padStart(2, "0")}`);
  } else if (/shorter|tighter|quicker/.test(t)) lines.push("Trim it tighter, keeping the best moments");

  if (/youtube(?!\s*shorts)|landscape|widescreen|16:9|wide/.test(t)) { aspect = "16:9"; lines.push("Widescreen 16:9 for YouTube"); }
  else if (/square|1:1/.test(t)) { aspect = "1:1"; lines.push("Square 1:1"); }
  else if (/4:5|feed|portrait post/.test(t)) { aspect = "4:5"; lines.push("Portrait 4:5 for the feed"); }
  else if (/vertical|9:16|tiktok|reel|short/.test(t)) lines.push("Reframe to vertical 9:16, following the subject");

  if (/best|highlight|strongest|good bits/.test(t)) lines.push("Best moments only, opening on the strongest shot");
  if (/beat|music|song|upbeat|chill|energetic/.test(t)) {
    const mood = /chill|calm|lofi|relax/.test(t) ? "a calm track" : /upbeat|energ|hype|fast/.test(t) ? "an upbeat track" : "a track that fits";
    lines.push(`Music: ${mood}, cut to the beat`);
  }
  if (/caption|subtitle|text on/.test(t)) lines.push("Captions, word by word, clear of the app buttons");
  if (/\bum+s?\b|filler|pause|silence/.test(t)) lines.push("Cut the ums and long pauses");
  if (/title|intro/.test(t)) lines.push("A title card at the start");
  for (const [re, label] of LOOKS) if (re.test(t)) { lines.push(label); break; }
  return { aspect, lines };
}
