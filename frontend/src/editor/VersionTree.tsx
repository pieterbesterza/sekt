import { useEffect, useMemo, useRef, useState } from "react";
import { Link } from "react-router-dom";
import { abs, api, NO_POSTER } from "../api";
import { Icon } from "../components/Icon";
import Modal from "../components/Modal";
import type { ProjectState, Version } from "./types";

const ROW = 58, LANE = 14;
const fmt = (s: number) => `${Math.floor(s / 60)}:${String(Math.round(s % 60)).padStart(2, "0")}`;

/** Versions as a small branch graph (built from `parent`): newest at the top, a new lane wherever an edit was made
 *  from an older version. Name, star, open, or pick two to compare. */
export function VersionTree({ st, pid, onActivate, onChanged, onCompare, freeLimit }: {
  st: ProjectState; pid: string; onActivate: (n: number) => void; onChanged: () => void;
  onCompare: (a: number, b: number) => void; freeLimit: number | null;
}) {
  const [naming, setNaming] = useState<number | null>(null);
  const [draft, setDraft] = useState("");
  const [pick, setPick] = useState<number | null>(null);
  const { rows, lanes } = useMemo(() => layout(st.versions), [st.versions]);
  const lanesW = (lanes + 1) * LANE;

  const save = async (v: Version, patch: { name?: string; starred?: boolean }) => {
    await api(`/api/projects/${pid}/versions/${v.number}`, { method: "PATCH", body: patch }).catch(() => {});
    onChanged();
  };
  const choose = (n: number) => {
    if (pick === null) { setPick(n); return; }
    if (pick !== n) onCompare(pick, n);
    setPick(null);
  };

  return (
    <div className="vtree">
      <div className="vtree-head tiny faint">
        {pick === null ? "Every change is a version. Click one to open it, or pick two to compare." : `Comparing v${pick} with… pick another version.`}
      </div>
      <div className="vtree-body" style={{ height: rows.length * ROW }}>
        <svg className="vtree-graph" width={lanesW} height={rows.length * ROW} aria-hidden="true">
          {rows.map((r) => r.parentRow === null ? null : (
            <path key={r.v.number} d={edge(r.lane, r.row, r.parentLane, r.parentRow)} />
          ))}
          {rows.map((r) => (
            <circle key={r.v.number} cx={r.lane * LANE + LANE / 2 + 2} cy={r.row * ROW + ROW / 2} r={r.v.number === st.current_version ? 5 : 3.5}
              className={r.v.number === st.current_version ? "on" : ""} />
          ))}
        </svg>
        {rows.map((r) => {
          const v = r.v;
          const on = v.number === st.current_version;
          return (
            <div key={v.number} className={`vtree-row ${on ? "on" : ""} ${pick === v.number ? "picked" : ""}`} style={{ top: r.row * ROW, left: lanesW, height: ROW }}>
              <button className="vtree-open" onClick={() => onActivate(v.number)} title={`Open v${v.number}`}>
                <img src={v.poster ? abs(v.poster) : NO_POSTER} alt="" width={40} height={40} loading="lazy" />
                <span className="grow" style={{ minWidth: 0 }}>
                  {naming === v.number ? null : (
                    <span className="vt">{v.name || v.prompt || v.summary[0] || "Edit"}</span>
                  )}
                  <span className="vs tc">v{v.number} · {fmt(v.duration)} · {v.aspect}{v.name && v.prompt ? ` · ${v.prompt}` : ""}</span>
                </span>
              </button>
              {naming === v.number && (
                <input className="vtree-name" autoFocus value={draft} maxLength={60} placeholder="Name this version"
                  onChange={(e) => setDraft(e.target.value)}
                  onBlur={() => { setNaming(null); if (draft !== v.name) save(v, { name: draft }); }}
                  onKeyDown={(e) => { if (e.key === "Enter") (e.target as HTMLInputElement).blur(); if (e.key === "Escape") { setDraft(v.name); setNaming(null); } }} />
              )}
              <span className="vtree-acts">
                <button className="btn xs icon ghost" onClick={() => { setDraft(v.name || ""); setNaming(v.number); }} title="Name" aria-label={`Name v${v.number}`}><Icon name="pencil" size={13} /></button>
                <button className={`btn xs icon ghost star ${v.starred ? "on" : ""}`} onClick={() => save(v, { starred: !v.starred })} aria-pressed={v.starred}
                  title={v.starred ? "Unstar" : "Star (kept when old versions are trimmed)"} aria-label={`Star v${v.number}`}>{v.starred ? "★" : "☆"}</button>
                <button className={`btn xs ${pick === v.number ? "on" : "ghost"}`} onClick={() => choose(v.number)} title="Compare with another version">A/B</button>
              </span>
            </div>
          );
        })}
      </div>
      {freeLimit !== null && (
        <div className="vtree-foot tiny faint">Free keeps the last {freeLimit} versions of a project (starred ones go last). <Link to="/pricing">Creator keeps them all.</Link></div>
      )}
    </div>
  );
}

type Row = { v: Version; row: number; lane: number; parentRow: number | null; parentLane: number };

function layout(versions: Version[]): { rows: Row[]; lanes: number } {
  const byNum = new Map(versions.map((v) => [v.number, v]));
  const kids = new Map<number, Version[]>();
  for (const v of versions) {
    const p = byNum.has(v.parent) ? v.parent : 0;
    kids.set(p, [...(kids.get(p) ?? []), v]);
  }
  const lane = new Map<number, number>();
  let next = 0;
  const visit = (v: Version, l: number) => {
    lane.set(v.number, l);
    const ch = (kids.get(v.number) ?? []).sort((a, b) => a.number - b.number);
    ch.forEach((c, i) => visit(c, i === 0 ? l : ++next));
  };
  (kids.get(0) ?? []).sort((a, b) => a.number - b.number).forEach((r, i) => visit(r, i === 0 ? 0 : ++next));
  const desc = [...versions].sort((a, b) => b.number - a.number);
  const rowOf = new Map(desc.map((v, i) => [v.number, i]));
  const rows = desc.map((v, i) => {
    const pr = byNum.has(v.parent) ? rowOf.get(v.parent)! : null;
    return { v, row: i, lane: lane.get(v.number) ?? 0, parentRow: pr, parentLane: pr === null ? 0 : lane.get(v.parent) ?? 0 };
  });
  return { rows, lanes: next };
}

function edge(l: number, r: number, pl: number, pr: number) {
  const x = l * LANE + LANE / 2 + 2, y = r * ROW + ROW / 2, px = pl * LANE + LANE / 2 + 2, py = pr * ROW + ROW / 2;
  if (x === px) return `M${x},${y} L${px},${py}`;
  return `M${x},${y} C${x},${y + ROW * 0.6} ${px},${y + ROW * 0.2} ${px},${Math.min(py, y + ROW)} L${px},${py}`;
}

/** Two versions side by side or under a wipe, playing in step. */
export function CompareModal({ st, pid, a, b, onClose, onReload }: {
  st: ProjectState; pid: string; a: number; b: number; onClose: () => void; onReload: () => void;
}) {
  const [mode, setMode] = useState<"split" | "wipe">("wipe");
  const [cut, setCut] = useState(0.5);
  const [playing, setPlaying] = useState(false);
  const va = useRef<HTMLVideoElement>(null), vb = useRef<HTMLVideoElement>(null);
  const A = st.versions.find((v) => v.number === a), B = st.versions.find((v) => v.number === b);

  useEffect(() => { // B follows A
    const id = window.setInterval(() => {
      const x = va.current, y = vb.current;
      if (x && y && Math.abs(x.currentTime - y.currentTime) > 0.15) y.currentTime = Math.min(x.currentTime, Math.max(0, (y.duration || 0) - 0.05));
    }, 250);
    return () => window.clearInterval(id);
  }, []);
  const toggle = () => {
    const x = va.current, y = vb.current;
    if (!x || !y) return;
    if (x.paused) { x.play().catch(() => {}); y.play().catch(() => {}); setPlaying(true); } else { x.pause(); y.pause(); setPlaying(false); }
  };
  const render = async (n: number) => { await api(`/api/projects/${pid}/versions/${n}/render`, { method: "POST" }); onReload(); };
  const drag = (e: React.PointerEvent<HTMLDivElement>) => {
    if (mode !== "wipe" || !(e.buttons & 1)) return;
    const r = e.currentTarget.getBoundingClientRect();
    setCut(Math.max(0, Math.min(1, (e.clientX - r.left) / r.width)));
  };
  const label = (v?: Version) => v ? `v${v.number}${v.name ? ` · ${v.name}` : ""}` : "";
  const missing = [A, B].filter((v) => v && !v.preview) as Version[];

  return (
    <Modal onClose={onClose} wide>
      <div className="row" style={{ marginBottom: 10, gap: 8 }}>
        <h2 className="grow">Compare {label(A)} and {label(B)}</h2>
        <div className="seg-toggle" role="group" aria-label="Compare mode">
          <button className={mode === "wipe" ? "on" : ""} onClick={() => setMode("wipe")}>Wipe</button>
          <button className={mode === "split" ? "on" : ""} onClick={() => setMode("split")}>Split</button>
        </div>
        <button className="btn sm icon ghost" onClick={onClose} aria-label="Close"><Icon name="x" /></button>
      </div>
      {missing.length > 0 ? (
        <div className="viewer-empty" style={{ minHeight: 200 }}><div className="col" style={{ alignItems: "center" }}>
          <div>{missing.map((v) => `v${v.number}`).join(" and ")} {missing.length > 1 ? "aren't" : "isn't"} rendered yet.</div>
          <div className="row" style={{ gap: 6 }}>{missing.map((v) => <button key={v.number} className="btn sm primary" onClick={() => render(v.number)}>Render v{v.number}</button>)}</div>
        </div></div>
      ) : (
        <div className={`compare-stage ${mode}`} onPointerDown={drag} onPointerMove={drag} style={{ ["--cut" as any]: `${cut * 100}%` }}>
          <figure><video ref={va} src={abs(A!.preview!)} poster={A!.poster ? abs(A!.poster) : undefined} playsInline muted={mode === "wipe"} onEnded={() => setPlaying(false)} /><figcaption>{label(A)}</figcaption></figure>
          <figure className="b"><video ref={vb} src={abs(B!.preview!)} poster={B!.poster ? abs(B!.poster) : undefined} playsInline muted /><figcaption>{label(B)}</figcaption></figure>
          {mode === "wipe" && <i className="compare-cut" aria-hidden="true" />}
        </div>
      )}
      <div className="row" style={{ marginTop: 10, gap: 8 }}>
        <button className="btn sm" onClick={toggle} disabled={missing.length > 0}><Icon name={playing ? "pause" : "play"} size={14} /> {playing ? "Pause" : "Play both"}</button>
        <span className="tiny faint grow">{mode === "wipe" ? "Drag across the picture to move the wipe. Sound is from the left version." : "Sound is from the left version."}</span>
      </div>
    </Modal>
  );
}
