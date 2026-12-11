import { useState } from "react";
import { Link } from "react-router-dom";
import { useApp } from "../App";
import { api, fmtTime } from "../api";
import { Icon } from "../components/Icon";

export type Beat = { beat: "hook" | "middle" | "cta"; text: string; quote?: string; shots: { asset_id: string; start: number; end: number }[] };
const BEAT_LABEL: Record<string, string> = { hook: "Hook", middle: "Middle", cta: "Call to action" };

/** Grow a beat's text box to its words (browsers without CSS field-sizing). */
const fit = (el: HTMLTextAreaElement | null) => {
  if (!el || CSS.supports("field-sizing", "content")) return;
  el.style.height = "auto";
  el.style.height = `${el.scrollHeight + 2}px`;
};

/** The story plan before the first cut: one row per beat, its words editable in place, removable, then "Build it".
 *  Editing is free; the build is included in the credit the outline cost. */
export function OutlineCard({ mid, beats, built, busy, clipName, onBuild }: {
  mid: string; beats: Beat[]; built: boolean; busy: boolean; clipName: (id: string) => string;
  onBuild: (mid: string, beats: Beat[]) => void;
}) {
  const [draft, setDraft] = useState<Beat[]>(beats);
  const locked = built || busy;
  const set = (i: number, text: string) => setDraft((d) => d.map((b, j) => (j === i ? { ...b, text } : b)));
  const drop = (i: number) => setDraft((d) => d.filter((_, j) => j !== i));
  const empty = draft.some((b) => !b.text.trim());

  return (
    <div className="outline-card">
      <ol>
        {draft.map((b, i) => (
          <li key={i}>
            <span className={`beat ${b.beat}`}>{BEAT_LABEL[b.beat] ?? b.beat}</span>
            <div className="beat-body">
              <textarea className="beat-text" rows={1} value={b.text} maxLength={160} disabled={locked} aria-label={`${BEAT_LABEL[b.beat] ?? "Beat"} ${i + 1}`}
                ref={fit} onChange={(e) => { set(i, e.target.value.replace(/\n/g, " ")); fit(e.target); }}
                onKeyDown={(e) => { if (e.key === "Enter") e.preventDefault(); }} />
              {b.quote && <div className="beat-quote">“{b.quote}”</div>}
              {b.shots.length > 0 && (
                <div className="beat-shots">
                  {b.shots.map((s, k) => <span key={k}><span className="ellipsis">{clipName(s.asset_id)}</span> <span className="tc">{fmtTime(s.start)}–{fmtTime(s.end)}</span></span>)}
                </div>
              )}
            </div>
            {!locked && draft.length > 1 && (
              <button className="btn xs icon ghost" onClick={() => drop(i)} aria-label={`Remove beat ${i + 1}`} title="Remove this beat"><Icon name="x" size={12} /></button>
            )}
          </li>
        ))}
      </ol>
      <div className="outline-foot">
        {built ? (
          <span className="small muted"><Icon name="check" size={13} /> Built</span>
        ) : (
          <>
            <button className="btn xs primary" disabled={busy || empty || draft.length === 0} onClick={() => onBuild(mid, draft)}>
              <Icon name="scissors" size={12} /> Build it
            </button>
            <span className="tiny faint">{empty ? "Every beat needs a few words." : "Edit the words first if you like. Building is included."}</span>
          </>
        )}
      </div>
    </div>
  );
}

type Offer = { kind: string; label: string; text: string; done?: "saved" | "dismissed" };

/** "Remember this?": after the same kind of correction twice, offer to keep it as a preference for every edit. */
export function RememberCard({ mid, offer, onDone }: { mid: string; offer: Offer; onDone: () => void }) {
  const { toast, reloadMe } = useApp();
  const [text, setText] = useState(offer.text);
  const [busy, setBusy] = useState(false);
  if (offer.done) {
    return (
      <div className="remember-card done small muted">
        {offer.done === "saved" ? <>Saved. <Link to="/settings#preferences" className="link">Your preferences</Link></> : "Okay, I won't ask about this again."}
      </div>
    );
  }
  const go = async (save: boolean) => {
    setBusy(true);
    try {
      if (save) await api("/api/taste", { body: { text, kind: offer.kind, message_id: mid } });
      else await api("/api/taste/dismiss", { body: { kind: offer.kind, message_id: mid } });
      if (save) { toast("I'll remember that for every edit", "ok"); reloadMe(); }
      onDone();
    } catch (e: any) {
      toast(e.message, "error");
    } finally {
      setBusy(false);
    }
  };
  return (
    <div className="remember-card">
      <label className="tiny faint" htmlFor={`rm-${mid}`}>Remember this for every edit?</label>
      <input id={`rm-${mid}`} className="input sm" value={text} maxLength={140} disabled={busy} onChange={(e) => setText(e.target.value)} />
      <div className="row" style={{ gap: 6 }}>
        <button className="btn xs primary" disabled={busy || !text.trim()} onClick={() => go(true)}>Remember</button>
        <button className="btn xs" disabled={busy} onClick={() => go(false)}>Not now</button>
      </div>
    </div>
  );
}
