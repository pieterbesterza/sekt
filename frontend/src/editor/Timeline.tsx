import { useEffect, useRef, useState } from "react";
import { abs, fmtTime } from "../api";
import { Icon } from "../components/Icon";
import type { ProjectState } from "./types";

type Props = {
  st: ProjectState; playhead: number; onSeek: (t: number) => void;
  selected: string | null; onSelect: (id: string | null) => void;
  onEdit: (ops: object[], label: string) => void; busy: boolean; onMusic: () => void;
};

const SPEEDS = [0.5, 0.75, 1, 1.25, 1.5, 2];

/** The edit as tracks: picture, text and music. Drag the ruler to scrub (it never starts playback), drag a clip
 *  to reorder it, and use the bar above for the selected clip. Every change is a free, undoable version. */
export default function Timeline({ st, playhead, onSeek, selected, onSelect, onEdit, busy, onMusic }: Props) {
  const [zoom, setZoom] = useState(1);
  const [drag, setDrag] = useState<string | null>(null);
  const [over, setOver] = useState<{ id: string; after: boolean } | null>(null);
  const [scrub, setScrub] = useState(false);
  const scrollRef = useRef<HTMLDivElement>(null);
  const total = st.total_duration || 0;
  const segs = st.timeline;
  const music = st.plan?.music ?? {};
  const [vol, setVol] = useState<number>(music.volume ?? 0.35);
  useEffect(() => setVol(music.volume ?? 0.35), [music.volume]);
  useEffect(() => {
    if (selected && !segs.some((s) => s.id === selected)) onSelect(null);
  }, [segs, selected, onSelect]);

  // keep the playhead in view while playing on a zoomed timeline
  useEffect(() => {
    const el = scrollRef.current;
    if (!el || zoom === 1 || !total) return;
    const x = (playhead / total) * el.scrollWidth;
    if (x < el.scrollLeft || x > el.scrollLeft + el.clientWidth - 20) el.scrollLeft = Math.max(0, x - el.clientWidth / 3);
  }, [playhead, zoom, total]);

  if (!segs.length) {
    return (
      <div className="timeline ed-tl">
        <div className="tl-bar"><span className="lbl">Timeline</span></div>
        <div className="tl-empty">Your clips appear here after the first edit. Then drag to reorder, click to trim, split, change speed or mute.</div>
      </div>
    );
  }

  const step = total / zoom > 300 ? 60 : total / zoom > 120 ? 20 : total / zoom > 45 ? 10 : total / zoom > 15 ? 5 : 2;
  const ticks: number[] = [];
  for (let t = 0; t <= total + 0.001; t += step) ticks.push(t);
  const texts = (st.plan?.texts ?? []) as { id: string; start: number; duration: number; text: string }[];
  const graphics = (st.plan?.elements ?? []) as { id: string; kind: string; start: number; duration: number }[];
  const broll = (st.plan?.overlays ?? []) as { id: string; start: number; src_start: number; src_end: number; speed: number; layout: string }[];
  const sounds = (st.plan?.sfx ?? []) as { id: string; sound: string; start: number }[];
  const hasLayers = graphics.length + broll.length + sounds.length > 0;
  const plainKind = (k: string) => k.replace(/_/g, " ");
  const idx = segs.findIndex((s) => s.id === selected);
  const sel = idx >= 0 ? segs[idx] : null;
  const atHead = segs.find((s) => playhead > s.out_start + 0.15 && playhead < s.out_start + s.duration - 0.15);
  const n = idx + 1;
  const edit = (ops: object[], label: string) => { if (!busy) onEdit(ops, label); };
  const trackName = !music.track ? "" : st.music.find((m) => m.id === music.track)?.title
    ?? st.assets.find((a) => `asset:${a.id}` === music.track)?.filename ?? "Your track";

  const timeAt = (clientX: number) => {
    const el = scrollRef.current;
    if (!el) return 0;
    const r = el.getBoundingClientRect();
    const x = clientX - r.left + el.scrollLeft;
    return Math.max(0, Math.min(total, (x / el.scrollWidth) * total));
  };
  const drop = (target: string, after: boolean) => {
    if (!drag || drag === target) return;
    const from = segs.findIndex((s) => s.id === drag);
    let to = segs.findIndex((s) => s.id === target) + (after ? 1 : 0); // 0-based slot before removal
    if (from < to) to -= 1;
    if (to === from) return;
    edit([{ op: "move", segment: drag, to_position: to + 1 }], `Moved clip ${from + 1} to position ${to + 1}`);
  };

  return (
    <div className="timeline ed-tl">
      <div className="tl-bar" role="toolbar" aria-label="Timeline tools">
        <span className="lbl">Timeline</span>
        <span className="tiny faint tc nowrap">{segs.length} clips · {fmtTime(total)}</span>
        <span className="tl-sep" />
        <button className="btn xs ghost" disabled={busy || !atHead} title="Cut the clip under the playhead in two (S)"
          onClick={() => atHead && edit([{ op: "split", at: Math.round(playhead * 100) / 100 }], `Split clip ${segs.indexOf(atHead) + 1}`)}>
          <Icon name="scissors" size={14} /> Split
        </button>
        {sel ? (
          <>
            <span className="tl-sep" />
            <span className="tiny nowrap" style={{ fontWeight: 650 }}>Clip {n}</span>
            <button className="btn xs icon ghost" title="Move earlier" aria-label="Move earlier" disabled={busy || idx === 0} onClick={() => edit([{ op: "move", segment: sel.id, to_position: n - 1 }], `Moved clip ${n} earlier`)}><Icon name="back" size={13} /></button>
            <button className="btn xs icon ghost" title="Move later" aria-label="Move later" disabled={busy || idx === segs.length - 1} onClick={() => edit([{ op: "move", segment: sel.id, to_position: n + 1 }], `Moved clip ${n} later`)}><span style={{ display: "inline-flex", transform: "scaleX(-1)" }}><Icon name="back" size={13} /></span></button>
            <button className="btn xs ghost" title="Start the clip half a second later" disabled={busy || sel.duration < 0.8} onClick={() => edit([{ op: "trim", segment: sel.id, start_delta: 0.5 }], `Trimmed the start of clip ${n}`)}>Trim start</button>
            <button className="btn xs ghost" title="End the clip half a second earlier" disabled={busy || sel.duration < 0.8} onClick={() => edit([{ op: "trim", segment: sel.id, end_delta: -0.5 }], `Trimmed the end of clip ${n}`)}>Trim end</button>
            <button className="btn xs ghost" title="Make the clip half a second longer" disabled={busy} onClick={() => edit([{ op: "trim", segment: sel.id, end_delta: 0.5 }], `Lengthened clip ${n}`)}>+0.5s</button>
            <label className="tiny faint row" style={{ gap: 4 }} title="Playback speed of this clip">
              <Icon name="gauge" size={13} />
              <select className="input" value={sel.speed} disabled={busy} aria-label="Clip speed"
                onChange={(e) => edit([{ op: "speed", factor: Number(e.target.value), segment: sel.id }], `Clip ${n} at ${e.target.value}×`)}>
                {(SPEEDS.includes(sel.speed) ? SPEEDS : [...SPEEDS, sel.speed].sort()).map((s) => <option key={s} value={s}>{s}×</option>)}
              </select>
            </label>
            <button className={`btn xs ${sel.muted ? "on" : "ghost"}`} disabled={busy} aria-pressed={sel.muted} title={sel.muted ? "Bring back this clip's sound" : "Mute this clip's own sound"}
              onClick={() => edit([{ op: "audio", segment: sel.id, mute: !sel.muted }], sel.muted ? `Unmuted clip ${n}` : `Muted clip ${n}`)}>
              <Icon name={sel.muted ? "mute" : "volume"} size={13} /> {sel.muted ? "Muted" : "Sound"}
            </button>
            <button className="btn xs icon ghost" title="Duplicate" aria-label="Duplicate clip" disabled={busy} onClick={() => edit([{ op: "duplicate", segment: sel.id }], `Duplicated clip ${n}`)}><Icon name="copy" size={13} /></button>
            <button className="btn xs icon ghost danger" title="Delete clip (Delete)" aria-label="Delete clip" disabled={busy || segs.length < 2} onClick={() => edit([{ op: "delete", segments: [sel.id] }], `Deleted clip ${n}`)}><Icon name="trash" size={13} /></button>
          </>
        ) : <span className="tl-hint hide-sm">Click a clip to edit it · drag to reorder</span>}
        <span className="grow" />
        {busy && <span className="spinner" style={{ width: 13, height: 13 }} />}
        <label className="tl-zoom" title="Zoom the timeline">
          <Icon name="search" size={13} />
          <input type="range" min={1} max={8} step={0.5} value={zoom} onChange={(e) => setZoom(Number(e.target.value))} aria-label="Timeline zoom" />
        </label>
      </div>

      <div className="tl-grid">
        <div className="tl-heads" aria-hidden="true">
          <div style={{ height: 23 }} />
          <div style={{ height: 59 }}><Icon name="film" size={13} /> <span>Video</span></div>
          <div style={{ height: 25 }}><Icon name="text" size={13} /> <span>Text</span></div>
          {hasLayers && <div style={{ height: 25 }}><Icon name="layers" size={13} /> <span>Layers</span></div>}
          <div style={{ height: 35 }}><Icon name="music" size={13} /> <span>Music</span></div>
        </div>
        <div className="tl-scroll" ref={scrollRef}>
          <div className="tl-inner" style={{ width: `${zoom * 100}%` }}>
            <div className="tl-ruler" title="Drag to scrub"
              onPointerDown={(e) => { e.currentTarget.setPointerCapture(e.pointerId); setScrub(true); onSeek(timeAt(e.clientX)); }}
              onPointerMove={(e) => scrub && onSeek(timeAt(e.clientX))}
              onPointerUp={() => setScrub(false)}>
              {ticks.map((t) => <span key={t} style={{ left: `${(t / Math.max(total, 0.01)) * 100}%` }}>{fmtTime(t)}</span>)}
              {ticks.map((t) => <i key={`i${t}`} style={{ left: `${(t / Math.max(total, 0.01)) * 100}%` }} />)}
            </div>
            <div className="tl-lane v">
              <div className="tl-track" role="listbox" aria-label="Clips in the edit">
                {segs.map((s, i) => (
                  <div key={s.id} role="option" aria-selected={s.id === selected} tabIndex={0} draggable={!busy}
                    className={`tl-seg ${s.id === selected ? "sel" : ""} ${drag === s.id ? "dragging" : ""} ${over?.id === s.id ? (over.after ? "drop-after" : "drop-before") : ""}`}
                    title={`${i + 1}. ${s.clip} ${fmtTime(s.start)}–${fmtTime(s.end)}${s.note ? `\n${s.note}` : ""}`}
                    onClick={() => { onSelect(s.id === selected ? null : s.id); onSeek(s.out_start + 0.02); }}
                    onKeyDown={(e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); onSelect(s.id); onSeek(s.out_start + 0.02); } }}
                    onDragStart={(e) => { setDrag(s.id); e.dataTransfer.effectAllowed = "move"; e.dataTransfer.setData("text/plain", s.id); }}
                    onDragEnd={() => { setDrag(null); setOver(null); }}
                    onDragOver={(e) => {
                      if (!drag) return;
                      e.preventDefault();
                      const r = e.currentTarget.getBoundingClientRect();
                      const after = e.clientX > r.left + r.width / 2;
                      if (over?.id !== s.id || over.after !== after) setOver({ id: s.id, after });
                    }}
                    onDrop={(e) => { e.preventDefault(); e.stopPropagation(); if (over) drop(s.id, over.after); setDrag(null); setOver(null); }}
                    style={{ flex: `${Math.max(s.duration, 0.01)} 1 0`, backgroundImage: s.thumb ? `url(${abs(s.thumb)})` : undefined }}>
                    <span className="idx">{i + 1}</span>
                    {(s.speed !== 1 || s.muted || !!s.hold) && <span className="badges">{s.speed !== 1 && <b>{s.speed}×</b>}{s.muted && <b>mute</b>}{!!s.hold && <b title="The picture pauses here">pause {s.hold}s</b>}</span>}
                    <span className="lbl">{s.clip}</span>
                  </div>
                ))}
              </div>
            </div>
            <div className="tl-lane t">
              {texts.map((t) => (
                <div key={t.id} className="tl-text" title={t.text.replace(/\*|:[a-z0-9_]+:/g, "").trim()} style={{ left: `${(t.start / total) * 100}%`, width: `${Math.max(1, (t.duration / total) * 100)}%` }}>{t.text.replace(/\*|:[a-z0-9_]+:/g, "").trim()}</div>
              ))}
            </div>
            {hasLayers && (
              <div className="tl-lane t">
                {broll.map((o) => {
                  const d = (o.src_end - o.src_start) / (o.speed || 1);
                  return <div key={o.id} className="tl-layer broll" title={`B-roll · ${o.layout}`} style={{ left: `${(o.start / total) * 100}%`, width: `${Math.max(1, (d / total) * 100)}%` }}>B-roll</div>;
                })}
                {graphics.map((e) => (
                  <div key={e.id} className="tl-layer" title={plainKind(e.kind)} style={{ left: `${(e.start / total) * 100}%`, width: `${Math.max(1, (e.duration / total) * 100)}%` }}>{plainKind(e.kind)}</div>
                ))}
                {sounds.map((c) => <span key={c.id} className="tl-sfx" title={`Sound: ${c.sound}`} style={{ left: `${(c.start / total) * 100}%` }} />)}
              </div>
            )}
            <div className="tl-lane m">
              {music.track ? (
                <div className="tl-music" title={`${trackName} · click to change`} onClick={onMusic} style={{ cursor: "pointer" }}>
                  <span className="nm">{trackName}</span>
                  <span className="tiny faint nowrap">{Math.round((music.volume ?? 0.35) * 100)}%{music.duck ? " · ducks" : ""}{music.beat_sync ? " · on beat" : ""}</span>
                </div>
              ) : (
                <button className="tl-music none" onClick={onMusic} style={{ font: "inherit", width: "100%" }}>
                  <Icon name="plus" size={13} /> <span className="tiny">Add music</span>
                </button>
              )}
            </div>
            <div className="tl-head" style={{ left: `${Math.min(100, (playhead / Math.max(total, 0.01)) * 100)}%` }} />
          </div>
        </div>
      </div>
      {music.track && (
        <div className="tl-bar" style={{ borderTop: "1px solid var(--line)", borderBottom: 0 }}>
          <span className="tiny faint">Music</span>
          <span className="mini-vol">
            <button className="btn xs icon ghost" disabled={busy} title={vol === 0 ? "Unmute the music" : "Mute the music"} aria-label="Mute music"
              onClick={() => edit([{ op: "music", track: music.track, volume: vol === 0 ? 0.35 : 0 }], vol === 0 ? "Music back on" : "Music muted")}>
              <Icon name={vol === 0 ? "mute" : "volume"} size={13} />
            </button>
            <input type="range" min={0} max={1} step={0.05} value={vol} disabled={busy} aria-label="Music volume"
              onChange={(e) => setVol(Number(e.target.value))}
              onPointerUp={() => vol !== music.volume && edit([{ op: "music", track: music.track, volume: vol }], `Music volume ${Math.round(vol * 100)}%`)}
              onKeyUp={() => vol !== music.volume && edit([{ op: "music", track: music.track, volume: vol }], `Music volume ${Math.round(vol * 100)}%`)} />
            <span className="tiny tc" style={{ width: 34 }}>{Math.round(vol * 100)}%</span>
          </span>
          <button className={`btn xs ${music.duck ? "on" : "ghost"}`} disabled={busy} aria-pressed={!!music.duck} title="Turn the music down while people talk"
            onClick={() => edit([{ op: "music", track: music.track, duck: !music.duck }], music.duck ? "Music stays at one volume" : "Music ducks under speech")}>Quieter under speech</button>
          <button className={`btn xs ${music.beat_sync ? "on" : "ghost"}`} disabled={busy} aria-pressed={!!music.beat_sync} title="Line the cuts up with the beat"
            onClick={() => edit([{ op: "music", track: music.track, beat_sync: !music.beat_sync }], music.beat_sync ? "Cuts off the beat" : "Cuts on the beat")}>Cut to the beat</button>
          <span className="grow" />
          <button className="btn xs ghost" onClick={onMusic}>Change track</button>
        </div>
      )}
    </div>
  );
}
