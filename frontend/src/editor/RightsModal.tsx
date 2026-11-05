import { useState } from "react";
import { Link } from "react-router-dom";
import { fmtBytes } from "../api";
import Modal from "../components/Modal";
import type { ProjectState } from "./types";

export default function RightsModal({ files, limits, onConfirm, onCancel, music = false, reference = false }: {
  files: { name: string; size: number }[]; limits: ProjectState["limits"]; onConfirm: () => void; onCancel: () => void; music?: boolean; reference?: boolean;
}) {
  const [own, setOwn] = useState(false);
  const [people, setPeople] = useState(music || reference);
  const total = files.reduce((n, f) => n + f.size, 0);
  const tooBig = files.filter((f) => f.size > limits.max_upload_mb * 1024 * 1024);
  if (reference) return (
    <Modal onClose={onCancel}>
      <h2>Copy this video's style</h2>
      <p className="muted small" style={{ marginTop: 6 }}>SEKT measures how it's edited (pace, captions, colour), keeps those notes and deletes the video. None of it appears in your edit.</p>
      <label className="check" style={{ margin: "12px 0" }}><input type="checkbox" checked={own} onChange={(e) => setOwn(e.target.checked)} /> <span>I'm allowed to upload this video for SEKT to study.</span></label>
      {tooBig.length > 0 && <div className="err">{tooBig[0].name} is over {limits.max_upload_mb} MB.</div>}
      <div className="row" style={{ justifyContent: "flex-end", marginTop: 16 }}>
        <button className="btn ghost" onClick={onCancel}>Cancel</button>
        <button className="btn primary" disabled={!own || tooBig.length > 0} onClick={onConfirm}>Study this video</button>
      </div>
    </Modal>
  );
  return (
    <Modal onClose={onCancel}>
      <h2>Upload {files.length} {music ? "track" : "file"}{files.length > 1 ? "s" : ""} ({fmtBytes(total)})</h2>
      <p className="muted small" style={{ marginTop: 6 }}>{music ? "Before we add your music, please confirm:" : "Before we process your footage, please confirm:"}</p>
      <div className="col" style={{ gap: 10, margin: "12px 0" }}>
        {music ? (
          <label className="check"><input type="checkbox" checked={own} onChange={(e) => setOwn(e.target.checked)} /> <span>I own this music or have a licence that lets me use it in my videos, including where I'll post them.</span></label>
        ) : <>
          <label className="check"><input type="checkbox" checked={own} onChange={(e) => setOwn(e.target.checked)} /> <span>I own this footage (and any music in it) or have permission to use it.</span></label>
          <label className="check"><input type="checkbox" checked={people} onChange={(e) => setPeople(e.target.checked)} /> <span>The identifiable people in it have agreed to being filmed and edited. For anyone under 18, a parent or guardian has agreed.</span></label>
        </>}
      </div>
      <div className="tiny faint">{music
        ? <>Up to {limits.max_upload_mb} MB and {limits.max_asset_minutes.toFixed(0)} minutes per track. Music doesn't count towards your daily footage minutes. See the <Link to="/legal/terms" target="_blank">Terms</Link>.</>
        : <>Beta limits: {limits.max_upload_mb} MB and {limits.max_asset_minutes.toFixed(0)} minutes per file, {limits.raw_minutes_per_day.toFixed(0)} minutes of footage per day. Originals are deleted after {limits.original_retention_days} days. See the <Link to="/legal/terms" target="_blank">Terms</Link>.</>}</div>
      {tooBig.length > 0 && <div className="err" style={{ marginTop: 10 }}>{tooBig.map((f) => f.name).join(", ")} {tooBig.length > 1 ? "are" : "is"} over {limits.max_upload_mb} MB and will be rejected.</div>}
      <div className="row" style={{ justifyContent: "flex-end", marginTop: 16 }}>
        <button className="btn ghost" onClick={onCancel}>Cancel</button>
        <button className="btn primary" disabled={!own || !people} onClick={onConfirm}>Confirm & upload</button>
      </div>
    </Modal>
  );
}
