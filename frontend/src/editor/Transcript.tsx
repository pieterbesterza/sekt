import { useEffect, useState } from "react";
import { api, fmtTime } from "../api";
import type { ProjectState } from "./types";

type Word = { text: string; original: string; start: number; end: number; asset_id: string; t: number; fixed: boolean };

type Props = {
  st: ProjectState; playhead: number; onSeek: (t: number) => void;
  onEdit: (ops: object[], label: string) => void; busy: boolean;
};

/** Edit by text: every spoken word of the current edit. Click a word to jump to it, shift-click to select a range
 *  and cut it out, or fix a word the captions got wrong. */
export default function Transcript({ st, playhead, onSeek, onEdit, busy }: Props) {
  const [words, setWords] = useState<Word[] | null>(null);
  const [sel, setSel] = useState<[number, number] | null>(null);
  const [fix, setFix] = useState("");

  useEffect(() => {
    let live = true;
    setWords(null);
    setSel(null);
    api<{ words: Word[] }>(`/api/projects/${st.project.id}/transcript`)
      .then((r) => live && setWords(r.words))
      .catch(() => live && setWords([]));
    return () => { live = false; };
  }, [st.project.id, st.current_version]);

  if (!st.current_version) return <div className="tx-empty small faint">The transcript appears after your first edit.</div>;
  if (!words) return <div className="tx-empty"><span className="spinner" /></div>;
  if (!words.length) return <div className="tx-empty small faint">No speech in this edit. Text editing works on clips where people talk.</div>;

  const [a, b] = sel ? [Math.min(...sel), Math.max(...sel)] : [-1, -1];
  const one = sel && a === b ? words[a] : null;
  const pick = (i: number, shift: boolean) => {
    if (shift && sel) setSel([sel[0], i]);
    else setSel([i, i]);
    setFix(words[i].text || words[i].original);
    onSeek(words[i].start);
  };
  const cut = () => {
    const s = words[a].start, e = words[b].end;
    onEdit([{ op: "cut_range", start: Math.max(0, s - 0.02), end: e + 0.02 }],
      `Cut "${words.slice(a, b + 1).map((w) => w.text || w.original).join(" ").slice(0, 60)}"`);
  };
  const saveFix = (text: string) => one && onEdit([{ op: "fix_caption", asset_id: one.asset_id, t: one.t, text }],
    text ? `Caption fixed: "${one.original}" → "${text}"` : `Hid "${one.original}" in the captions`);

  return (
    <div className="tx">
      <div className="tx-words scroll" aria-label="Transcript">
        {words.map((w, i) => {
          const now = playhead >= w.start && playhead < w.end;
          return (
            <span key={`${w.asset_id}-${w.t}`}><span title={`${fmtTime(w.start)}${w.fixed ? ` · was "${w.original}"` : ""}`}
              className={`tx-w ${i >= a && i <= b ? "sel" : ""} ${now ? "now" : ""} ${w.fixed ? "fixed" : ""} ${!w.text ? "hidden" : ""}`}
              onClick={(e) => pick(i, e.shiftKey)}>{w.text || w.original}</span>{" "}</span>
          );
        })}
      </div>
      <div className="tx-tools">
        {!sel ? <span className="tiny faint">Click a word to jump there · shift-click to select a range to cut</span> : (
          <>
            <button className="btn sm danger" disabled={busy} onClick={cut}>Cut {b - a + 1} word{b > a ? "s" : ""}</button>
            {one && (
              <form className="row grow" style={{ gap: 6 }} onSubmit={(e) => { e.preventDefault(); if (fix.trim() && fix.trim() !== one.text) saveFix(fix.trim()); }}>
                <input className="input sm grow" value={fix} maxLength={60} onChange={(e) => setFix(e.target.value)} aria-label="Correct this word" />
                <button className="btn sm" disabled={busy || !fix.trim() || fix.trim() === one.text}>Fix</button>
                <button type="button" className="btn sm ghost" disabled={busy} title={one.text ? "Hide this word in the captions" : "Show it again"}
                  onClick={() => saveFix(one.text ? "" : one.original)}>{one.text ? "Hide" : "Show"}</button>
              </form>
            )}
            <div className="grow" />
            <button className="btn sm ghost" onClick={() => setSel(null)}>Clear</button>
          </>
        )}
      </div>
    </div>
  );
}
