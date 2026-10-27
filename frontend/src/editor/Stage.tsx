import { useEffect, useRef, useState, type MutableRefObject } from "react";
import { abs, fmtTime } from "../api";
import { Icon } from "../components/Icon";
import type { Asset, Job, ProjectState } from "./types";

type Props = {
  st: ProjectState; previewJob?: Job; onActivate: (n: number) => void; seekRef: MutableRefObject<(t: number) => void>;
  onTime: (t: number) => void; scopeAsset: Asset | null; onFiles: (f: FileList) => void; onRender: (n: number) => void;
  playRef?: MutableRefObject<() => void>;
};

export default function Stage({ st, previewJob, onActivate, seekRef, onTime, scopeAsset, onFiles, onRender, playRef }: Props) {
  const videoRef = useRef<HTMLVideoElement>(null);
  const fileRef = useRef<HTMLInputElement>(null);
  const [mode, setMode] = useState<"after" | "before">("after");
  const cur = st.versions.find((v) => v.number === st.current_version);
  const parent = cur ? st.versions.find((v) => v.number === cur.parent) : undefined;
  const shown = mode === "before" && parent ? parent : cur;

  useEffect(() => setMode("after"), [st.current_version]);
  useEffect(() => {
    seekRef.current = (t: number) => {
      const v = videoRef.current;
      if (v) {
        v.currentTime = t;
        v.play().catch(() => {});
      }
    };
    if (playRef) playRef.current = () => {
      const v = videoRef.current;
      if (v) (v.paused ? v.play().catch(() => {}) : v.pause());
    };
  }, [seekRef, playRef]);

  let src: string | null = null;
  let label = "";
  if (scopeAsset?.proxy) {
    src = abs(scopeAsset.proxy);
    label = `Clip: ${scopeAsset.filename}`;
  } else if (shown?.preview) {
    src = abs(shown.preview);
    label = `v${shown.number}${mode === "before" ? " (before)" : ""}`;
  }
  const rendering = previewJob && (!cur?.preview || previewJob.payload?.version === st.current_version);

  return (
    <>
      <div className="glass player">
        {src ? (
          <video key={src} ref={videoRef} src={src} controls playsInline autoPlay={!scopeAsset}
            onTimeUpdate={(e) => !scopeAsset && onTime((e.target as HTMLVideoElement).currentTime)} />
        ) : st.assets.length === 0 ? (
          <div className="placeholder">
            <div className="drop" onClick={() => fileRef.current?.click()}>
              <Icon name="upload" size={34} />
              <h2 style={{ marginTop: 10 }}>Drop your raw footage here</h2>
              <div className="muted small" style={{ marginTop: 6 }}>Phone videos, vlogs, talking heads, events. MP4, MOV, MKV, WebM, plus photos and music (MP3/WAV). Up to 2 GB each.</div>
              <button className="btn primary" style={{ marginTop: 16 }}>Choose files</button>
            </div>
            <input ref={fileRef} type="file" multiple hidden accept="video/*,audio/*,image/*" onChange={(e) => e.target.files && onFiles(e.target.files)} />
          </div>
        ) : cur && !cur.preview && !rendering ? (
          <div className="placeholder col" style={{ alignItems: "center" }}>
            <Icon name="film" size={30} />
            <div>Preview for v{cur.number} isn't rendered.</div>
            <button className="btn primary sm" onClick={() => onRender(cur.number)}>Render preview</button>
          </div>
        ) : (
          <div className="placeholder col" style={{ alignItems: "center" }}>
            <Icon name="sparkles" size={30} />
            <div>{cur ? "Rendering your preview…" : "Tell me what to make in the chat. The preview appears here."}</div>
          </div>
        )}
        {rendering && previewJob && (
          <div className="glass strong status">
            <span className="spinner" />
            <div className="grow">
              <div className="small" style={{ fontWeight: 600 }}>{previewJob.status === "queued" ? "Waiting for the renderer…" : previewJob.message || "Rendering preview"}</div>
              <div className={`progress ${previewJob.status === "queued" ? "indeterminate" : ""}`} style={{ marginTop: 6 }}><i style={{ width: `${previewJob.progress * 100}%` }} /></div>
            </div>
            <span className="small faint">{Math.round(previewJob.progress * 100)}%</span>
          </div>
        )}
      </div>
      <div className="glass player-bar">
        <span className="small faint" style={{ marginRight: 4 }}>Versions</span>
        <div className="row scroll" style={{ gap: 5, overflowX: "auto", maxWidth: "58%" }}>
          {st.versions.length === 0 && <span className="small faint">none yet</span>}
          {st.versions.map((v) => (
            <button key={v.number} className={`vpill ${v.number === st.current_version ? "on" : ""}`} title={`${v.prompt}\n${v.summary.join("\n")}`}
              onClick={() => onActivate(v.number)}>v{v.number}</button>
          ))}
        </div>
        <div className="grow" />
        {label && <span className="small muted">{label}{cur && !scopeAsset ? ` · ${fmtTime(shown?.duration ?? 0)}` : ""}</span>}
        {parent && !scopeAsset && (
          <div className="seg-toggle">
            <button className={mode === "before" ? "on" : ""} onClick={() => setMode("before")} disabled={!parent.preview} title={parent.preview ? "" : "Before-version not rendered"}>Before</button>
            <button className={mode === "after" ? "on" : ""} onClick={() => setMode("after")}>After</button>
          </div>
        )}
      </div>
    </>
  );
}
