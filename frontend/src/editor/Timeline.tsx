import { abs, fmtTime } from "../api";
import type { ProjectState } from "./types";

const HUES = [262, 190, 330, 150, 35, 210, 290, 0];

export default function Timeline({ st, playhead, onSeek }: { st: ProjectState; playhead: number; onSeek: (t: number) => void }) {
  const total = st.total_duration || 0;
  const segs = st.timeline;
  if (!segs.length) {
    return <div className="glass timeline"><div className="small faint" style={{ padding: "18px 4px" }}>The timeline appears after your first edit. It shows which clips and moments the AI used. Click a block to jump there.</div></div>;
  }
  const assetHue: Record<string, number> = {};
  st.assets.forEach((a, i) => (assetHue[a.id] = HUES[i % HUES.length]));
  const step = total > 300 ? 60 : total > 120 ? 20 : total > 45 ? 10 : 5;
  const ticks = [];
  for (let t = 0; t <= total; t += step) ticks.push(t);
  const texts = (st.plan?.texts ?? []) as { start: number; duration: number; text: string }[];
  return (
    <div className="glass timeline">
      <div className="row small tl-meta" style={{ marginBottom: 6 }}>
        <span style={{ fontWeight: 650 }}>Timeline</span>
        <span className="faint nowrap">{segs.length} clips · {fmtTime(total)}</span>
        <div className="grow" />
        {st.plan?.captions?.enabled && <span className="chip tiny">captions: {st.plan.captions.style}</span>}
        {st.plan?.music?.track && <span className="chip cyan tiny">♪ {st.music.find((m) => m.id === st.plan.music.track)?.title ?? "your track"}{st.plan.music.beat_sync ? " · on beat" : ""}</span>}
        {st.plan?.reframe?.aspect !== "source" && <span className="chip tiny">{st.plan.reframe.aspect}</span>}
        {st.plan?.color?.preset !== "none" && <span className="chip tiny">{st.plan.color.preset}</span>}
      </div>
      <div className="tl-ruler">{ticks.map((t) => <span key={t} style={{ left: `${(t / total) * 100}%` }}>{fmtTime(t)}</span>)}</div>
      <div className="tl-track">
        {segs.map((s, i) => (
          <div key={s.id} className="tl-seg" title={`${i + 1}. ${s.clip} ${fmtTime(s.start)}–${fmtTime(s.end)}${s.speed !== 1 ? ` · ${s.speed}×` : ""}${s.note ? `\n${s.note}` : ""}`}
            onClick={() => onSeek(s.out_start + 0.05)}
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
  );
}
