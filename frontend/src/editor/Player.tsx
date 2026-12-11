import { isApp, pickClips, type Uploadable } from "../native";
import { useCallback, useEffect, useLayoutEffect, useRef, useState, type MutableRefObject } from "react";
import { abs, api, NO_POSTER } from "../api";
import { Handles, LiveCanvas, LiveEngine, ReframeBox, useFps, type LiveLayout } from "./Live";
import { Icon } from "../components/Icon";
import type { Asset, Job, ProjectState } from "./types";

export type PlayerApi = {
  toggle: () => void; pause: () => void; seek: (t: number) => void; step: (dt: number) => void;
  shuttle: (dir: -1 | 0 | 1) => void; time: () => number;
};

type Props = {
  st: ProjectState; previewJob?: Job; scopeAsset: Asset | null; busy: boolean;
  apiRef: MutableRefObject<PlayerApi | null>; onTime: (t: number) => void;
  onFiles: (f: FileList | Uploadable[]) => void; onRender: (n: number) => void; onEdit: (ops: object[], label: string) => void;
};

type Media = {
  currentTime: number; readonly duration: number; readonly paused: boolean; playbackRate: number;
  volume: number; muted: boolean; loop: boolean; play(): Promise<void>; pause(): void;
};

const ASPECTS: [string, string][] = [["9:16", "9:16"], ["1:1", "1:1"], ["4:5", "4:5"], ["16:9", "16:9"]];
const PREFS = "sekt-player";

type Prefs = { volume: number; muted: boolean; loop: boolean; safe: boolean; live: boolean };
const DEFAULTS: Prefs = { volume: 1, muted: false, loop: false, safe: false, live: false };
function loadPrefs(): Prefs {
  try {
    return { ...DEFAULTS, ...JSON.parse(localStorage.getItem(PREFS) || "{}") };
  } catch {
    return DEFAULTS;
  }
}

const tc = (s: number) => {
  if (!isFinite(s) || s < 0) s = 0;
  const m = Math.floor(s / 60);
  const r = s - m * 60;
  return `${m}:${r.toFixed(1).padStart(4, "0")}`;
};

/** The viewer. Never plays on its own: playback starts only from the play button, a click on the picture or
 *  Space. The picture is fitted to the panel at its real aspect ratio, so nothing is cropped at any size. */
export default function Player({ st, previewJob, scopeAsset, busy, apiRef, onTime, onFiles, onRender, onEdit }: Props) {
  const videoRef = useRef<HTMLVideoElement>(null);
  const fitRef = useRef<HTMLDivElement>(null);
  const viewRef = useRef<HTMLDivElement>(null);
  const fileRef = useRef<HTMLInputElement>(null);
  const [mode, setMode] = useState<"after" | "before">("after");
  const [playing, setPlaying] = useState(false);
  const [time, setTime] = useState(0);
  const [dur, setDur] = useState(0);
  const [natural, setNatural] = useState<[number, number] | null>(null);
  const [box, setBox] = useState<[number, number]>([0, 0]);
  const [prefs, setPrefs] = useState(loadPrefs);
  const [scrubbing, setScrubbing] = useState(false);
  const shuttleRate = useRef(0);
  const resumeAt = useRef<number | null>(null);
  const [L, setL] = useState<(LiveLayout & { v: number }) | null>(null);
  const [engine, setEngine] = useState<LiveEngine | null>(null);
  const [framing, setFraming] = useState(false);
  const fps = useFps(engine);
  const m = (): Media | null => engine ?? videoRef.current;

  const cur = st.versions.find((v) => v.number === st.current_version);
  const parent = cur ? st.versions.find((v) => v.number === cur.parent) : undefined;
  const shown = mode === "before" && parent ? parent : cur;
  useEffect(() => setMode("after"), [st.current_version]);

  // the live recipe for the current version: drives the in-browser preview and the handles on the picture
  const pid = st.project.id, vn = st.current_version;
  useEffect(() => {
    if (!vn) { setL(null); return; }
    let gone = false;
    api<LiveLayout>(`/api/projects/${pid}/versions/${vn}/live`).then((x) => { if (!gone) setL({ ...x, v: vn }); }).catch(() => {});
    return () => { gone = true; };
  }, [pid, vn]);
  const liveOk = prefs.live && !!L && !scopeAsset && mode === "after";
  useEffect(() => {
    if (!liveOk || !L) return;
    const e = new LiveEngine(L);
    e.on = { play: () => setPlaying(true), pause: () => setPlaying(false), ended: () => setPlaying(false) };
    setEngine(e);
    return () => { e.destroy(); setEngine(null); setPlaying(false); };
  }, [liveOk]); // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => { if (engine && L) engine.setLayout(L); }, [engine, L]);
  const lv = !!engine && !!L;

  let src: string | null = null;
  let poster: string | undefined; // a still until it plays: phones otherwise show a grey placeholder
  let label = "";
  if (scopeAsset?.proxy) {
    src = abs(scopeAsset.proxy);
    poster = scopeAsset.thumb ? abs(scopeAsset.thumb) : undefined;
    label = `Clip: ${scopeAsset.filename}`;
  } else if (shown?.preview) {
    src = abs(shown.preview);
    poster = shown.poster ? abs(shown.poster) : undefined;
    label = "";
  }
  const rendering = !!previewJob && (!cur?.preview || previewJob.payload?.version === st.current_version);
  const planAspect: string = st.plan?.reframe?.aspect ?? "source";

  useEffect(() => {
    try { localStorage.setItem(PREFS, JSON.stringify(prefs)); } catch { /* private mode */ }
    const v = m();
    if (v) { v.volume = prefs.volume; v.muted = prefs.muted; v.loop = prefs.loop; }
  }, [prefs, src, engine]); // eslint-disable-line react-hooks/exhaustive-deps

  // a new source keeps the playhead where it was (so "after" lands where "before" was) and stays paused
  useEffect(() => {
    resumeAt.current = videoRef.current ? videoRef.current.currentTime : null;
    setPlaying(false);
    setNatural(null);
  }, [src]);

  // fit the frame to the panel at the video's aspect ratio
  useLayoutEffect(() => {
    const el = fitRef.current;
    if (!el) return;
    const ro = new ResizeObserver(([e]) => setBox([e.contentRect.width, e.contentRect.height]));
    ro.observe(el);
    return () => ro.disconnect();
  }, [src]);
  const fallbackAr = planAspect === "9:16" ? 9 / 16 : planAspect === "1:1" ? 1 : planAspect === "4:5" ? 0.8 : 16 / 9;
  const ar = lv ? L!.width / L!.height : natural ? natural[0] / natural[1] : fallbackAr;
  let fw = box[0], fh = box[0] / ar;
  if (fh > box[1]) { fh = box[1]; fw = fh * ar; }
  const vertical = ar < 0.9;

  // smooth playhead while playing, plus fast-forward / rewind for J and L
  useEffect(() => {
    if (!playing && !shuttleRate.current) return;
    let raf = 0;
    let last = performance.now();
    const tick = (now: number) => {
      const v = m();
      if (v) {
        if (shuttleRate.current < 0) v.currentTime = Math.max(0, v.currentTime - ((now - last) / 1000) * 2);
        setTime(v.currentTime);
        if (!scopeAsset) onTime(v.currentTime);
      }
      last = now;
      raf = requestAnimationFrame(tick);
    };
    raf = requestAnimationFrame(tick);
    return () => cancelAnimationFrame(raf);
  }, [playing, scopeAsset, onTime, engine]); // eslint-disable-line react-hooks/exhaustive-deps

  const seek = useCallback((t: number) => {
    const v = m();
    if (!v) return;
    v.currentTime = Math.max(0, Math.min(t, (v.duration || dur || t) - 0.01));
    setTime(v.currentTime);
    if (!scopeAsset) onTime(v.currentTime);
  }, [dur, scopeAsset, onTime, engine]); // eslint-disable-line react-hooks/exhaustive-deps
  const toggle = useCallback(() => {
    const v = m();
    if (!v) return;
    shuttleRate.current = 0;
    v.playbackRate = 1;
    if (v.paused) v.play().catch(() => {}); else v.pause();
  }, [engine]); // eslint-disable-line react-hooks/exhaustive-deps
  apiRef.current = {
    toggle, seek, time: () => m()?.currentTime ?? 0,
    pause: () => m()?.pause(),
    step: (dt) => { m()?.pause(); seek((m()?.currentTime ?? 0) + dt); },
    shuttle: (dir) => {
      const v = m();
      if (!v) return;
      if (dir === 0) { shuttleRate.current = 0; v.playbackRate = 1; v.pause(); return; }
      if (dir > 0) { shuttleRate.current = 0; v.playbackRate = v.paused ? 1 : Math.min(4, v.playbackRate * 2); v.play().catch(() => {}); return; }
      shuttleRate.current = -1; v.pause(); setPlaying(true); // rewind is driven by the animation loop
    },
  };

  const scrubTo = (e: React.PointerEvent<HTMLDivElement>) => {
    const r = e.currentTarget.getBoundingClientRect();
    seek(((e.clientX - r.left) / r.width) * ((lv ? L!.total : dur) || 0));
  };
  const fullscreen = () => {
    const el = viewRef.current;
    if (!el) return;
    if (document.fullscreenElement) document.exitFullscreen().catch(() => {});
    else el.requestFullscreen?.().catch(() => {});
  };
  const D = lv ? L!.total : dur;
  const pct = D ? Math.min(100, (time / D) * 100) : 0;
  const showHandles = !!L && L.v === vn && !playing && !scrubbing && !scopeAsset && mode === "after" && !busy && (lv || !!src);
  const empty = st.assets.length === 0;

  return (
    <div className="ed-view" ref={viewRef}>
      <div className="viewer-stage" data-tour="preview">
        {src && parent && !scopeAsset && (
          <div className="seg-toggle compare" role="group" aria-label="Compare with the previous version">
            <button className={mode === "before" ? "on" : ""} onClick={() => setMode("before")} disabled={!parent.preview} title={parent.preview ? `v${parent.number}, before the last change` : "The previous version isn't rendered"}>Before</button>
            <button className={mode === "after" ? "on" : ""} onClick={() => setMode("after")}>After</button>
          </div>
        )}
        {src || lv ? (
          <div className="viewer-fit" ref={fitRef}>
            {box[0] > 0 && (
              <div className="viewer-frame" style={{ width: Math.floor(fw), height: Math.floor(fh) }}>
                {lv ? <LiveCanvas engine={engine!} width={Math.floor(fw)} height={Math.floor(fh)} onClick={toggle} /> : src && <video key={src} ref={videoRef} src={src} poster={poster ?? NO_POSTER} playsInline preload="auto" className="video-reveal"
                  onClick={toggle}
                  onPlay={() => setPlaying(true)}
                  onPause={() => { if (!shuttleRate.current) setPlaying(false); }}
                  onEnded={() => setPlaying(false)}
                  onLoadedMetadata={(e) => {
                    const v = e.currentTarget;
                    setNatural(v.videoWidth && v.videoHeight ? [v.videoWidth, v.videoHeight] : null);
                    setDur(v.duration || 0);
                    v.volume = prefs.volume; v.muted = prefs.muted; v.loop = prefs.loop;
                    if (resumeAt.current) v.currentTime = Math.min(resumeAt.current, Math.max(0, v.duration - 0.05));
                    resumeAt.current = null;
                    setTime(v.currentTime);
                  }}
                  onTimeUpdate={(e) => { if (!playing) { setTime(e.currentTarget.currentTime); if (!scopeAsset) onTime(e.currentTarget.currentTime); } }} />}
                {!playing && !scrubbing && <button className="big-play" onClick={toggle} aria-label="Play"><Icon name="play" size={24} /></button>}
                {label && <span className="viewer-label">{label}</span>}
                {prefs.safe && vertical && <SafeZones />}
                {showHandles && <Handles L={L!} time={time} fw={Math.floor(fw)} fh={Math.floor(fh)} onEdit={onEdit} />}
                {lv && (
                  <span className="live-badge" title={L!.skipped.length ? `The live view leaves out: ${L!.skipped.join(", ")}. The rendered preview and the export have everything.` : "Drawn in your browser from the clips. The export matches."}>
                    Live · {fps} fps{L!.skipped.length > 0 && " · simplified"}
                  </span>
                )}
              </div>
            )}
          </div>
        ) : empty ? (
          <div className="viewer-empty">
            <div className="drop" onClick={async () => {
              if (isApp) { // Android's photo picker; the clips upload natively and keep going in the background
                try { const c = await pickClips(); if (c.length) onFiles(c); return; } catch { /* the browser's picker */ }
              }
              fileRef.current?.click();
            }}>
              <Icon name="upload" size={30} />
              <h2>Drop your raw footage here</h2>
              <div className="muted small" style={{ marginTop: 6 }}>Phone videos, vlogs, talking heads, events, photos. MP4, MOV, MKV or WebM, up to {st.limits.max_upload_mb} MB each. Add music in the Music tab.</div>
              <button className="btn primary" style={{ marginTop: 16 }}>Choose files</button>
            </div>
            <input ref={fileRef} type="file" multiple hidden accept="video/*,image/*" onChange={(e) => { if (e.target.files) onFiles(e.target.files); e.target.value = ""; }} />
          </div>
        ) : cur && !cur.preview && !rendering ? (
          <div className="viewer-empty"><div className="col" style={{ alignItems: "center" }}>
            <Icon name="film" size={28} />
            <div>The preview for v{cur.number} isn't rendered.</div>
            <button className="btn primary sm" onClick={() => onRender(cur.number)}>Render preview</button>
          </div></div>
        ) : (
          <div className="viewer-empty">{!(rendering && previewJob) && ( // while rendering, the playhead and the status card say it
            <div className="col" style={{ alignItems: "center", maxWidth: 340 }}>
              {cur ? <span className="spinner" /> : <Icon name="sparkles" size={28} />}
              <div>{cur ? "Rendering your preview…" : "Pick a style or describe your video in the chat. The preview appears here."}</div>
            </div>
          )}</div>
        )}
        {framing && L && (
          <ReframeBox L={L} time={time} onClose={() => setFraming(false)} onEdit={onEdit}
            thumb={st.assets.find((a) => a.id === (L.segments.find((s) => time >= s.out_start && time < s.out_start + s.duration) ?? L.segments[0])?.asset_id)?.thumb ?? null} />
        )}
        {rendering && previewJob && previewJob.status !== "queued" && ( // the playhead renders its way across
          <div className="render-scan" aria-hidden="true" style={{ ["--p" as any]: `${Math.max(2, previewJob.progress * 100)}%` }}>
            <i className="render-veil" /><i className="render-head" />
          </div>
        )}
        {rendering && previewJob && (
          <div className="viewer-status" role="status">
            <span className="spinner" />
            <div className="grow">
              <div className="small" style={{ fontWeight: 600 }}>{previewJob.status === "queued" ? "Waiting for the renderer…" : previewJob.message || "Rendering preview"}</div>
              <div className={`progress ${previewJob.status === "queued" ? "indeterminate" : ""}`} style={{ marginTop: 6 }}><i style={{ width: `${previewJob.progress * 100}%` }} /></div>
            </div>
            <span className="small faint tc">{Math.round(previewJob.progress * 100)}%</span>
          </div>
        )}
      </div>

      <div className="transport">
        <div className={`scrub full ${scrubbing ? "on" : ""}`} role="slider" aria-label="Playback position" aria-valuemin={0} aria-valuemax={Math.round(D)} aria-valuenow={Math.round(time)} tabIndex={src || lv ? 0 : -1}
          onKeyDown={(e) => { if (e.key === "ArrowLeft") { e.preventDefault(); seek(time - 1); } else if (e.key === "ArrowRight") { e.preventDefault(); seek(time + 1); } }}
          onPointerDown={(e) => { if (!src && !lv) return; e.currentTarget.setPointerCapture(e.pointerId); setScrubbing(true); m()?.pause(); scrubTo(e); }}
          onPointerMove={(e) => scrubbing && scrubTo(e)}
          onPointerUp={() => setScrubbing(false)}>
          <div className="rail" /><div className="fill" style={{ width: `${pct}%` }} /><div className="knob" style={{ left: `${pct}%` }} />
        </div>
        <button className="btn xs icon ghost" onClick={() => seek(0)} disabled={!src && !lv} title="Go to start (Home)" aria-label="Go to start"><Icon name="skipback" size={14} /></button>
        <button className="btn sm icon" onClick={toggle} disabled={!src && !lv} title="Play / pause (Space)" aria-label={playing ? "Pause" : "Play"}><Icon name={playing ? "pause" : "play"} size={15} /></button>
        <button className="btn xs icon ghost" onClick={() => seek(D)} disabled={!src && !lv} title="Go to end (End)" aria-label="Go to end"><Icon name="skipfwd" size={14} /></button>
        <span className="tc"><b>{tc(time)}</b> / {tc(D)}</span>
        <span className="vol">
          <button className="btn xs icon ghost" onClick={() => setPrefs((p) => ({ ...p, muted: !p.muted }))} title={prefs.muted ? "Unmute preview" : "Mute preview"} aria-label={prefs.muted ? "Unmute" : "Mute"}>
            <Icon name={prefs.muted || prefs.volume === 0 ? "mute" : "volume"} size={15} />
          </button>
          <input type="range" min={0} max={1} step={0.05} value={prefs.muted ? 0 : prefs.volume} aria-label="Preview volume"
            onChange={(e) => setPrefs((p) => ({ ...p, volume: Number(e.target.value), muted: false }))} />
        </span>
        <button className={`btn xs icon ${prefs.loop ? "on" : "ghost"}`} onClick={() => setPrefs((p) => ({ ...p, loop: !p.loop }))} title="Loop playback" aria-pressed={prefs.loop} aria-label="Loop"><Icon name="loop" size={14} /></button>
        <span className="grow" />
        {!scopeAsset && st.current_version > 0 && (
          <button className={`btn xs ${prefs.live ? "on" : "ghost"}`} onClick={() => setPrefs((p) => ({ ...p, live: !p.live }))} aria-pressed={prefs.live}
            title="Live preview: plays your edit straight away in the browser, without waiting for a render">Live</button>
        )}
        {!scopeAsset && L && planAspect !== "source" && (
          <button className={`btn xs ${framing ? "on" : "ghost"}`} onClick={() => { m()?.pause(); setFraming((f) => !f); }} disabled={busy}
            title="Drag the crop to choose what stays in the frame"><Icon name="frame" size={14} /> <span className="hide-sm">Frame</span></button>
        )}
        {!scopeAsset && st.current_version > 0 && (
          <div className="seg-toggle" role="group" aria-label="Frame shape">
            {ASPECTS.map(([a, l]) => (
              <button key={a} className={planAspect === a ? "on" : ""} disabled={busy || planAspect === a} title={`Reframe to ${a}`}
                onClick={() => onEdit([{ op: "reframe", aspect: a }], `Reframed to ${a}`)}>{l}</button>
            ))}
          </div>
        )}
        {vertical && (src || lv) && (
          <button className={`btn xs ${prefs.safe ? "on" : "ghost"}`} onClick={() => setPrefs((p) => ({ ...p, safe: !p.safe }))} aria-pressed={prefs.safe}
            title="Show where TikTok, Reels and Shorts put their buttons and captions"><Icon name="phone" size={14} /> <span className="hide-sm">Safe zones</span></button>
        )}
        <button className="btn xs icon ghost" onClick={fullscreen} disabled={!src && !lv} title="Full screen (F)" aria-label="Full screen"><Icon name="expand" size={14} /></button>
      </div>
    </div>
  );
}

/** Where the platforms' own buttons, captions and progress bar cover a vertical video (approximate, TikTok/Reels). */
function SafeZones() {
  return (
    <div className="safe-zone" aria-hidden="true">
      <i style={{ left: 0, right: 0, top: 0, height: "11%" }} /><span style={{ left: 6, top: 4 }}>top bar</span>
      <i style={{ right: 0, top: "38%", width: "15%", bottom: "20%" }} /><span style={{ right: 4, top: "39%" }}>buttons</span>
      <i style={{ left: 0, right: 0, bottom: 0, height: "20%" }} /><span style={{ left: 6, bottom: "14%" }}>caption & audio</span>
    </div>
  );
}
