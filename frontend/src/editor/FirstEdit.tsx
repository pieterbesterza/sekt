import { useMemo, useState } from "react";
import { Link } from "react-router-dom";
import { useApp } from "../App";
import { Icon } from "../components/Icon";
import Modal from "../components/Modal";
import { useStyles } from "./Styles";

/** Once the first footage is ready, SEKT asks what to make instead of editing straight away.
 *  Picking only the style is an instant (free) edit; anything else goes to the AI as one chat message. */
type Choice = { id: string; label: string; detail: string; ask: string; paid?: boolean };

const CHOICES: Choice[] = [
  { id: "captions", label: "Add captions", detail: "Word-by-word, timed to the speech", ask: "Add captions." },
  { id: "music", label: "Add music that fits", detail: "From the library, ducked under speech", ask: "Add background music that fits the mood." },
  { id: "vertical", label: "Make it vertical", detail: "9:16 for Shorts, TikTok and Reels", ask: "Make it vertical (9:16) for Shorts, TikTok and Reels." },
  { id: "short", label: "Keep it under 30 seconds", detail: "Only the strongest moments", ask: "Keep it under 30 seconds, using only the strongest moments." },
  { id: "tighten", label: "Cut pauses and filler words", detail: "Removes the ums, ahs and dead air", ask: "Cut the pauses and filler words." },
  { id: "colour", label: "Make the colours pop", detail: "A clean grade across every clip", ask: "Colour grade it so it looks clean and consistent." },
  { id: "voiceover", label: "Add an AI voiceover", detail: "A narrator reads a script SEKT writes", ask: "Write a short voiceover script and add it as an AI voiceover.", paid: true },
];

export default function FirstEdit({ styleId, draft, sample, onStyle, onSend, onSkip }: {
  styleId?: string | null; draft?: string; sample?: boolean;
  onStyle: (style: string) => void; onSend: (message: string) => void; onSkip: () => void;
}) {
  const { me } = useApp();
  const styles = useStyles();
  const style = styles.find((s) => s.id === styleId);
  const paid = !!me?.plan && me.plan !== "free";
  const [cut, setCut] = useState(true);
  const [picked, setPicked] = useState<Set<string>>(() => new Set(draft ? [] : ["captions", "music"]));
  const [text, setText] = useState(draft ?? "");
  const credits = me?.credits?.total ?? 0;
  const ai = !!me?.ai_available;
  const freeEdit = !!sample && !!me?.sample_edit; // the sample project's first AI edit is on SEKT

  const usesAi = picked.size > 0 || text.trim().length > 0 || (cut && !styleId);
  const outOfEdits = usesAi && (!ai || (credits <= 0 && !freeEdit));
  const nothing = !cut && !usesAi;

  const message = useMemo(() => {
    const parts: string[] = [];
    if (cut) parts.push(style ? `Make a first cut in the ${style.name} style.` : "Make a first cut with the best moments.");
    for (const c of CHOICES) if (picked.has(c.id)) parts.push(c.ask);
    if (text.trim()) parts.push(text.trim());
    return parts.join(" ");
  }, [cut, picked, text, style]);

  const toggle = (id: string) => setPicked((p) => {
    const n = new Set(p);
    if (n.has(id)) n.delete(id); else n.add(id);
    return n;
  });

  const go = () => {
    if (nothing || outOfEdits) return;
    if (!usesAi && styleId) onStyle(styleId); // just the style: instant and free
    else onSend(message);
  };

  return (
    <Modal onClose={onSkip} label="What should SEKT do with your footage?">
      <div className="first-edit">
        <div className="row" style={{ alignItems: "flex-start" }}>
          <div className="grow">
            <h2>Your footage is ready</h2>
            <p className="small muted" style={{ margin: "4px 0 0" }}>What should SEKT do with it? Tick what you want, or describe it in your own words.</p>
          </div>
          <button className="btn sm icon ghost" onClick={onSkip} aria-label="Close"><Icon name="x" /></button>
        </div>

        <fieldset className="fe-list">
          <legend className="sr-only">What to do</legend>
          <label className="fe-item">
            <input type="checkbox" checked={cut} onChange={(e) => setCut(e.target.checked)} />
            <span><b>{style ? `First cut in the ${style.name} style` : "Make a first cut"}</b>
              <small>{style ? style.blurb : "Picks the best moments and puts them in order"}</small></span>
          </label>
          {CHOICES.map((c) => {
            const locked = c.paid && !paid;
            return (
              <label key={c.id} className={`fe-item ${locked ? "locked" : ""}`}>
                <input type="checkbox" checked={picked.has(c.id)} disabled={locked} onChange={() => toggle(c.id)} />
                <span><b>{c.label}{c.paid && <span className="chip tiny violet" style={{ marginLeft: 8 }}>Creator & Pro</span>}</b>
                  <small>{locked ? <>Included with a paid plan. <Link to="/pricing">See plans</Link></> : c.detail}</small></span>
              </label>
            );
          })}
        </fieldset>

        <label className="fe-own">
          <span className="small" style={{ fontWeight: 600 }}>Or in your own words</span>
          <textarea rows={3} value={text} maxLength={1500} onChange={(e) => setText(e.target.value)}
            placeholder="e.g. A 45-second recap for Instagram. Start with the jump, end on the sunset, upbeat music."
            onKeyDown={(e) => { if (e.key === "Enter" && (e.metaKey || e.ctrlKey)) go(); }} />
        </label>

        <div className="fe-foot">
          <span className="tiny faint grow">
            {outOfEdits ? (!ai ? "AI editing isn't available right now. Untick the extras to make an instant cut." : <>You're out of AI edits. <Link to="/wallet">Top up</Link> or untick the extras for an instant cut.</>)
              : usesAi ? (freeEdit ? "Free: your first AI edit on the sample" : `Uses 1 AI edit · ${credits} left`) : nothing ? "Pick at least one thing, or skip." : "Instant and free"}
          </span>
          <button className="btn ghost" onClick={onSkip}>I'll edit myself</button>
          <button className="btn primary" onClick={go} disabled={nothing || outOfEdits}><Icon name="sparkles" size={15} /> Make my video</button>
        </div>
      </div>
    </Modal>
  );
}
