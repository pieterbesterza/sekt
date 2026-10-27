import { useEffect, useState } from "react";
import { abs, fmtTime } from "../api";
import { Icon } from "../components/Icon";
import type { ProjectState } from "./types";

const HUES = [262, 190, 330, 150, 35, 210, 290, 0];
const LOOKS: Record<string, string> = { teal_orange: "teal & orange", bw: "black & white" };

type Props = {
  st: ProjectState; playhead: number; onSeek: (t: number) => void;
  selected: string | null; onSelect: (id: string | null) => void;
  onEdit: (ops: object[], label: string) => void; busy: boolean;
};

/** The edit as clips in order. Click a clip to select it, then move, trim, split, duplicate or delete it by hand
 *  (each change is a free, undoable version). Zoom stretches long edits so short clips stay clickable. */
export default function Timeline({ st, playhead, onSeek, selected, onSelect, onEdit, busy }: Props) {
  const [zoom, setZoom] = useState(1);
  const total = st.total_duration || 0;
  const segs = st.timeline;
  useEffect(() => {
    if (selected && !segs.some((s) => s.id === selected)) onSelect(null);
  }, [segs, selected, onSelect]);
  if (!segs.length) {
    return <div className="glass timeline"><div className="small faint" style={{ padding: "18px 4px" }}>The timeline appears after your first edit. Click a clip to move, trim, split or delete it by hand.</div></div>;
  }
  const assetHue: Record<string, number> = {};
  st.assets.forEach((a, i) => (assetHue[a.id] = HUES[i % HUES.length]));
  const step = total / zoom > 300 ? 60 : total / zoom > 120 ? 20 : total / zoom > 45 ? 10 : 5;
  const ticks = [];
  for (let t = 0; t <= total; t += step) ticks.push(t);
  const texts = (st.plan?.texts ?? []) as { start: number; duration: number; text: string }[];
  const idx = segs.findIndex((s) => s.id === selected);
  const sel = idx >= 0 ? segs[idx] : null;
  const inSel = sel && playhead > sel.out_start + 0.15 && playhead < sel.out_start + sel.duration - 0.15;
  const n = idx + 1;
  const edit = (ops: object[], label: string) => !busy && onEdit(ops, label);

  return (
    <div className="glass timeline">
      <div className="row small tl-meta" style={{ marginBottom: 6 }}>
        <span style={{ fontWeight: 650 }}>Timeline</span>
        <span className="faint nowrap">{segs.length} clips · {fmtTime(total)}</span>
        <div className="grow" />
        {st.plan?.captions?.enabled && <span className="chip tiny">captions: {st.plan.captions.style}</span>}
        {st.plan?.music?.track && <span className="chip cyan tiny">♪ {st.music.find((m) => m.id === st.plan.music.track)?.title ?? st.assets.find((a) => `asset:${a.id}` === st.plan.music.track)?.filename ?? "your track"}{st.plan.music.beat_sync ? " · on beat" : ""}</span>}
        {st.plan?.reframe?.aspect !== "source" && <span className="chip tiny">{st.plan.reframe.aspect}</span>}
        {st.plan?.color?.preset !== "none" && <span className="chip tiny">{LOOKS[st.plan.color.preset] ?? st.plan.color.preset}</span>}
        {st.plan?.watermark?.enabled && <span className="chip tiny">logo</span>}
        <label className="tl-zoom" title="Zoom the timeline">
          <Icon name="search" size={13} />
          <input type="range" min={1} max={6} step={0.5} value={zoom} onChange={(e) => setZoom(Number(e.target.value))} aria-label="Timeline zoom" />
        </label>
      </div>
      <div className="tl-scroll">
        <div style={{ width: `${zoom * 100}%`, minWidth: "100%" }}>
          <div className="tl-ruler">{ticks.map((t) => <span key={t} style={{ left: `${(t / total) * 100}%`, transform: t === 0 ? "none" : undefined }}>{fmtTime(t)}</span>)}</div>
          <div className="tl-track" role="listbox" aria-label="Clips in the edit">
            {segs.map((s, i) => (
              <div key={s.id} role="option" aria-selected={s.id === selected} tabIndex={0}
                className={`tl-seg ${s.id === selected ? "sel" : ""}`}
                title={`${i + 1}. ${s.clip} ${fmtTime(s.start)}–${fmtTime(s.end)}${s.speed !== 1 ? ` · ${s.speed}×` : ""}${s.note ? `\n${s.note}` : ""}\nClick to select · Delete key removes it`}
                onClick={() => { onSelect(s.id === selected ? null : s.id); onSeek(s.out_start + 0.05); }}
                onKeyDown={(e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); onSelect(s.id); onSeek(s.out_start + 0.05); } }}
                style={{ flex: `${Math.max(s.duration, 0.01)} 1 0`, backgroundImage: `linear-gradient(hsla(${assetHue[s.asset_id] ?? 260},70%,50%,.35), hsla(${assetHue[s.asset_id] ?? 260},70%,30%,.5)), url(${abs(s.thumb)})` }}>
                <span className="idx">{i + 1}</span>
                <span className="lbl">{s.clip}{s.speed !== 1 ? ` · ${s.speed}×` : ""}{s.muted ? " · muted" : ""}</span>
              </div>
            ))}
            <div className="tl-head" style={{ left: `${Math.min(100, (playhead / Math.max(total, 0.01)) * 100)}%` }} />
          </div>
          {(texts.length > 0 || st.plan?.music?.track) && (
            <div className="tl-sub">
              {st.plan?.music?.track && <i className="music" style={{ top: 9, height: 5 }} />}
              {texts.map((t, i) => <i key={i} className="text" title={t.text} style={{ left: `${(t.start / total) * 100}%`, width: `${(t.duration / total) * 100}%`, top: 1, height: 7 }} />)}
            </div>
          )}
        </div>
      </div>
      {sel ? (
        <div className="tl-tools" role="toolbar" aria-label={`Clip ${n} tools`}>
          <span className="small" style={{ fontWeight: 650 }}>Clip {n}</span>
          <span className="tiny faint nowrap">{fmtTime(sel.duration)}</span>
          <div className="grow" />
          <button className="btn sm icon ghost" title="Move earlier" disabled={busy || idx === 0} onClick={() => edit([{ op: "move", segment: sel.id, to_position: n - 1 }], `Moved clip ${n} earlier`)}>◀</button>
          <button className="btn sm icon ghost" title="Move later" disabled={busy || idx === segs.length - 1} onClick={() => edit([{ op: "move", segment: sel.id, to_position: n + 1 }], `Moved clip ${n} later`)}>▶</button>
          <span className="tl-sep" />
          <button className="btn sm ghost" title="Start the clip half a second later" disabled={busy || sel.duration < 0.8} onClick={() => edit([{ op: "trim", segment: sel.id, start_delta: 0.5 }], `Trimmed the start of clip ${n}`)}>⇥ start</button>
          <button className="btn sm ghost" title="End the clip half a second earlier" disabled={busy || sel.duration < 0.8} onClick={() => edit([{ op: "trim", segment: sel.id, end_delta: -0.5 }], `Trimmed the end of clip ${n}`)}>end ⇤</button>
          <button className="btn sm ghost" title="Make the clip half a second longer" disabled={busy} onClick={() => edit([{ op: "trim", segment: sel.id, end_delta: 0.5 }], `Lengthened clip ${n}`)}>+0.5s</button>
          <span className="tl-sep" />
          <button className="btn sm ghost" title={inSel ? "Cut the clip in two at the playhead" : "Move the playhead inside this clip to split it"} disabled={busy || !inSel}
            onClick={() => edit([{ op: "split", at: Math.round(playhead * 100) / 100 }], `Split clip ${n}`)}><Icon name="scissors" size={14} /> Split</button>
          <button className="btn sm ghost" title="Duplicate" disabled={busy} onClick={() => edit([{ op: "duplicate", segment: sel.id }], `Duplicated clip ${n}`)}><Icon name="layers" size={14} /></button>
          <button className="btn sm ghost danger" title="Delete clip (Delete key)" disabled={busy || segs.length < 2} onClick={() => edit([{ op: "delete", segments: [sel.id] }], `Deleted clip ${n}`)}><Icon name="trash" size={14} /></button>
        </div>
      ) : (
        <div className="tl-tools hint tiny faint">Click a clip to move, trim, split, duplicate or delete it. Every change is a version you can undo.</div>
      )}
    </div>
  );
}
