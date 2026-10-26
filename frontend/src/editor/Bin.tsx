import { useRef, useState } from "react";
import { abs, api, fmtDur, fmtTime } from "../api";
import { Icon } from "../components/Icon";
import type { Uploading } from "../pages/Editor";
import type { Asset, Job, ProjectState } from "./types";

type Props = {
  st: ProjectState; jobs: Job[]; uploads: Uploading[]; scope: string | null; setScope: (s: string | null) => void;
  onFiles: (f: FileList) => void; onDelete: (id: string) => void;
};

const FLAG_CLASS: Record<string, string> = { speech: "cyan", blurry: "amber", shaky: "amber", dark: "amber", "no audio": "" };

export default function Bin({ st, jobs, uploads, scope, setScope, onFiles, onDelete }: Props) {
  const fileRef = useRef<HTMLInputElement>(null);
  const [over, setOver] = useState(false);
  const used = new Set(st.timeline.map((s) => s.asset_id));
  return (
    <aside className="glass bin">
      <div className="bin-head">
        <div className="grow"><div style={{ fontWeight: 650 }}>Media</div><div className="tiny faint">Click a clip to edit only that clip</div></div>
        <button className="btn sm" onClick={() => fileRef.current?.click()}><Icon name="upload" size={14} /> Add</button>
        <input ref={fileRef} type="file" multiple hidden accept="video/*,audio/*,image/*" onChange={(e) => { e.target.files && onFiles(e.target.files); e.target.value = ""; }} />
      </div>
      <div className="bin-list scroll">
        {uploads.map((u) => (
          <div key={u.key} className="clip">
            <div className="ct">
              <div className="ph">{u.error ? <Icon name="alert" /> : <span className="spinner" />}</div>
              <div className="grow">
                <div className="small ellipsis" style={{ fontWeight: 600 }}>{u.name}</div>
                {u.error ? <div className="tiny" style={{ color: "#fecaca" }}>{u.error}</div> : (
                  <>
                    <div className="tiny faint">Uploading {Math.round(u.progress * 100)}%</div>
                    <div className="progress" style={{ marginTop: 5 }}><i style={{ width: `${u.progress * 100}%` }} /></div>
                  </>
                )}
              </div>
            </div>
          </div>
        ))}
        {st.assets.map((a) => (
          <Clip key={a.id} a={a} job={jobs.find((j) => j.kind === "analyze" && j.payload?.asset_id === a.id)} selected={scope === a.id}
            used={used.has(a.id)} onClick={() => setScope(scope === a.id ? null : a.id)} onDelete={() => onDelete(a.id)} />
        ))}
        {st.assets.length === 0 && uploads.length === 0 && (
          <div className={`drop ${over ? "over" : ""}`} onClick={() => fileRef.current?.click()}
            onDragEnter={() => setOver(true)} onDragLeave={() => setOver(false)} onDrop={() => setOver(false)}>
            <Icon name="upload" size={24} />
            <div className="small" style={{ marginTop: 8 }}>Drop clips here</div>
          </div>
        )}
      </div>
    </aside>
  );
}

function Clip({ a, job, selected, used, onClick, onDelete }: { a: Asset; job?: Job; selected: boolean; used: boolean; onClick: () => void; onDelete: () => void }) {
  const [detail, setDetail] = useState<any>(null);
  const toggleTranscript = async (e: React.MouseEvent) => {
    e.stopPropagation();
    if (detail) return setDetail(null);
    setDetail(await api(`/api/assets/${a.id}`));
  };
  return (
    <div className={`clip ${selected ? "sel" : ""}`} onClick={a.status === "ready" ? onClick : undefined}>
      <div className="ct">
        {a.thumb ? <img src={abs(a.thumb)} alt="" loading="lazy" /> : <div className="ph">{a.kind === "audio" ? <Icon name="music" /> : a.status === "failed" ? <Icon name="alert" /> : <span className="spinner" />}</div>}
        <div className="grow">
          <div className="row" style={{ gap: 4 }}>
            <div className="small ellipsis grow" style={{ fontWeight: 600 }} title={a.filename}>{a.filename}</div>
            <button className="btn sm icon ghost danger" style={{ width: 24, height: 24 }} title="Remove clip" onClick={(e) => { e.stopPropagation(); onDelete(); }}><Icon name="trash" size={13} /></button>
          </div>
          {a.status === "ready" ? (
            <>
              <div className="tiny faint">{fmtDur(a.duration)}{a.width ? ` · ${a.width}×${a.height}` : ""}{a.kind === "audio" ? " · music" : ""}{used ? " · in edit" : ""}</div>
              <div className="flags">{a.flags.map((f) => <span key={f} className={`chip tiny ${FLAG_CLASS[f] ?? ""}`} style={{ height: 19 }}>{f}</span>)}</div>
            </>
          ) : a.status === "failed" ? (
            <div className="tiny" style={{ color: "#fecaca" }}>{a.error || "Analysis failed"}</div>
          ) : (
            <>
              <div className="tiny faint ellipsis">{job?.message || "Waiting to analyse"}</div>
              <div className={`progress ${!job || job.status === "queued" ? "indeterminate" : ""}`} style={{ marginTop: 5 }}><i style={{ width: `${(job?.progress ?? 0) * 100}%` }} /></div>
            </>
          )}
        </div>
      </div>
      {a.status === "ready" && a.flags.includes("speech") && (
        <button className="btn sm ghost" style={{ marginTop: 6, height: 24, width: "100%" }} onClick={toggleTranscript}>{detail ? "Hide transcript" : "Show transcript"}</button>
      )}
      {detail?.sentences && (
        <div className="transcript scroll" onClick={(e) => e.stopPropagation()}>
          {detail.sentences.map((s: any, i: number) => <p key={i}><b>{fmtTime(s.s)}</b>{s.text}</p>)}
        </div>
      )}
    </div>
  );
}
