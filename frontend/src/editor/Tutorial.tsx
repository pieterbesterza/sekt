import { useEffect, useLayoutEffect, useRef, useState } from "react";
import { useNavigate } from "react-router-dom";
import { api } from "../api";
import { Icon } from "../components/Icon";
import { startSample } from "../tutorial";
import type { ProjectState } from "./types";

type Stage = "add" | "wait" | "ask" | "making" | "watch" | "tweak" | "export" | "done";
type MobileTab = "chat" | "tl" | "media";

const TOTAL = 5;
const STAGES: Record<Stage, { step: number; title: string; body: string; target?: string; tab?: MobileTab }> = {
  add: { step: 1, title: "Add your clips", body: "Pick a few clips from your phone or computer. Rough, unedited footage is perfect.", target: "clips", tab: "media" },
  wait: { step: 1, title: "SEKT is watching your clips", body: "It's finding the best moments and noting what's said. Longer clips take a little longer.", target: "clips", tab: "media" },
  ask: { step: 2, title: "Say what you want", body: "Describe the video the way you'd tell an editor: how long, what vibe, where it's going.", target: "ask", tab: "chat" },
  making: { step: 2, title: "Making your first cut", body: "SEKT is choosing shots and checking the result. This can take a minute or two.", target: "ask", tab: "chat" },
  watch: { step: 3, title: "Watch your first cut", body: "Press play. Nothing is final: every change is saved as a version you can go back to.", target: "preview" },
  tweak: { step: 4, title: "Change one thing", body: "Ask for a change in plain words, as many times as you like.", target: "ask", tab: "chat" },
  export: { step: 5, title: "Export it", body: "Choose where you're posting and SEKT renders the final video.", target: "export" },
  done: { step: 5, title: "That's your first video", body: "It'll be under Exports when it's ready. Open this guide again any time with the ? button at the top." },
};

type Rect = { top: number; left: number; width: number; height: number };

function place(r: Rect | null, cw: number, ch: number) {
  const vw = window.innerWidth, vh = window.innerHeight, gap = 14, edge = 16;
  if (vw < 900) { // a phone: docked to whichever end of the screen the target isn't using
    const low = r ? r.top + r.height / 2 > vh / 2 : true;
    return low ? { left: edge, top: 58 } : { left: edge, top: vh - ch - 66 };
  }
  if (!r) return { left: vw - cw - 24, top: vh - ch - 24 };
  const y = Math.min(Math.max(r.top, 60), vh - ch - edge);
  if (r.left + r.width + gap + cw < vw - edge) return { left: r.left + r.width + gap, top: y };
  if (r.left - gap - cw > edge) return { left: r.left - gap - cw, top: y };
  const x = Math.min(Math.max(r.left, edge), vw - cw - edge);
  return r.top - gap - ch > 56 ? { left: x, top: r.top - gap - ch } : { left: x, top: Math.min(r.top + r.height + gap, vh - ch - edge) };
}

/** The first-video guide. It teaches by doing: every step is the real action in the real project, and moves on when the
 *  person has done it, so finishing the guide means they've made a video. It never blocks the editor. */
export default function Tutorial({ st, uploads, thinking, onSend, onTab, onClose }: {
  st: ProjectState; uploads: number; thinking: boolean; onSend: (m: string) => void; onTab: (t: MobileTab) => void;
  onClose: (finished: boolean) => void;
}) {
  const media = st.assets.filter((a) => a.kind !== "audio");
  const ready = media.filter((a) => a.status === "ready");
  const speech = ready.some((a) => a.flags.includes("speech"));
  const version = st.versions.find((v) => v.number === st.current_version);
  // only an export made during this guide counts: reopened on a finished project, it starts over from the cut
  const exportsAtOpen = useRef(st.exports.length);
  const exporting = st.exports.length > exportsAtOpen.current;
  const [late, setLate] = useState<"watch" | "tweak" | "export">("watch");
  const nav = useNavigate();
  const [sampling, setSampling] = useState(false);
  // no footage to hand: carry on the guide in a ready copy of SEKT's sample clips (this empty project goes)
  const useSample = async () => {
    setSampling(true);
    try {
      const to = await startSample(true);
      if (!st.assets.length) api(`/api/projects/${st.project.id}`, { method: "DELETE" }).catch(() => {});
      nav(to);
    } catch {
      setSampling(false);
    }
  };
  const baseline = useRef(0);

  let stage: Stage;
  if (exporting) stage = "done";
  else if (!media.length && !uploads) stage = "add";
  else if (!ready.length) stage = "wait";
  else if (!st.current_version) stage = thinking ? "making" : "ask";
  else if (late === "tweak" && thinking) stage = "tweak";
  else stage = late;

  useEffect(() => { // a new version during "change one thing" is the change: on to export
    if (late === "tweak" && st.versions.length > baseline.current) setLate("export");
  }, [late, st.versions.length]);

  const s = STAGES[stage];
  const [rect, setRect] = useState<Rect | null>(null);
  const [modal, setModal] = useState(false);
  const card = useRef<HTMLDivElement>(null);
  const [pos, setPos] = useState({ left: -9999, top: 0 });

  useEffect(() => { if (s.tab) onTab(s.tab); }, [stage]); // eslint-disable-line react-hooks/exhaustive-deps

  useLayoutEffect(() => { // the panels resize and scroll under us: keep following the target
    const measure = () => {
      setModal(!!document.querySelector(".overlay"));
      const el = s.target ? document.querySelector<HTMLElement>(`[data-tour="${s.target}"]`) : null;
      const b = el?.getBoundingClientRect();
      const r = b && b.width > 0 ? { top: b.top, left: b.left, width: b.width, height: b.height } : null;
      setRect((old) => (JSON.stringify(old) === JSON.stringify(r) ? old : r));
      const c = card.current;
      if (c) {
        const next = place(r, c.offsetWidth, c.offsetHeight);
        setPos((old) => (old.left === next.left && old.top === next.top ? old : next));
      }
    };
    measure();
    const t = window.setInterval(measure, 250);
    window.addEventListener("resize", measure);
    return () => { window.clearInterval(t); window.removeEventListener("resize", measure); };
  }, [stage, s.target]);

  if (modal) return null; // the rights check and export dialog are part of the step: stay out of their way

  const example = stage === "ask"
    ? (speech ? "Make a 30-second vertical video of the best part, with captions" : "Make a 30-second vertical video of the best shots, with music")
    : stage === "tweak" ? "Make it punchier" : null;

  return (
    <>
      {rect && <div className="tour-ring" style={{ top: rect.top - 3, left: rect.left - 3, width: rect.width + 6, height: rect.height + 6 }} aria-hidden="true" />}
      <div ref={card} className="tour-card" role="dialog" aria-label="First video guide" style={{ top: pos.top, left: pos.left }}>
        <div className="tour-progress" aria-label={`Step ${s.step} of ${TOTAL}`}>
          {Array.from({ length: TOTAL }, (_, i) => <i key={i} className={i < s.step ? "on" : ""} />)}
        </div>
        <div key={stage} className="tour-step" aria-live="polite">
          <h3>{stage === "done" && <Icon name="check" size={16} />} {s.title}</h3>
          <p>{s.body}</p>
        </div>
        {stage === "watch" && !version?.preview && <p className="tour-wait"><span className="spinner" style={{ width: 11, height: 11 }} /> Rendering your preview</p>}
        <div className="tour-actions">
          {stage === "done"
            ? <button className="btn sm primary" onClick={() => onClose(true)}>Finish</button>
            : <button className="btn sm ghost tour-skip" onClick={() => onClose(false)}>Skip guide</button>}
          {stage === "add" && <button className="btn sm" disabled={sampling} onClick={useSample}>{sampling ? <span className="spinner" style={{ width: 11, height: 11 }} /> : <Icon name="film" size={13} />} Use sample footage</button>}
          {example && !thinking && <button className="btn sm primary" onClick={() => onSend(example)} title={example}>{stage === "ask" ? "Use an example" : `Try “${example}”`}</button>}
          {stage === "watch" && <button className="btn sm primary" disabled={!version?.preview} onClick={() => { baseline.current = st.versions.length; setLate("tweak"); }}>Next</button>}
          {stage === "tweak" && !thinking && <button className="btn sm" onClick={() => setLate("export")}>It's fine as it is</button>}
        </div>
      </div>
    </>
  );
}
