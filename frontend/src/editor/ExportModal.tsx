import { useState } from "react";
import { api } from "../api";
import { useApp } from "../App";
import { Icon } from "../components/Icon";
import Modal from "../components/Modal";
import { ExportRow, WatchModal, type ExportItem } from "../pages/Dashboard";
import type { Job, ProjectState } from "./types";

const SHAPES: Record<string, [number, number]> = { "16:9": [48, 27], "9:16": [20, 36], "1:1": [30, 30], "4:5": [27, 34] };

export default function ExportModal({ st, jobs, onClose, onChange }: { st: ProjectState; jobs: Job[]; onClose: () => void; onChange: () => void }) {
  const { toast } = useApp();
  const [watch, setWatch] = useState<ExportItem | null>(null);
  const go = async (preset: string) => {
    try {
      await api(`/api/projects/${st.project.id}/export`, { body: { preset } });
      toast("Export started", "ok");
      onChange();
    } catch (e: any) {
      toast(e.message, "error");
    }
  };
  const progress = (e: ExportItem) => jobs.find((j) => j.id === e.job_id);
  return (
    <Modal onClose={onClose} wide>
      <div className="row" style={{ marginBottom: 4 }}>
        <h2 className="grow">Export v{st.current_version}</h2>
        <button className="btn sm icon ghost" onClick={onClose}><Icon name="x" /></button>
      </div>
      <div className="muted small" style={{ marginBottom: 16 }}>Full quality H.264 MP4, loudness set to −14 LUFS (what YouTube and TikTok expect). If the shape differs from your edit, I reframe it around the subject.</div>
      <div className="presets">
        {st.presets.map((p) => {
          const [w, h] = SHAPES[p.aspect] ?? [40, 24];
          return (
            <button key={p.id} className="preset" onClick={() => go(p.id)}>
              <div className="shape" style={{ width: w, height: h }} />
              <div style={{ fontWeight: 650 }}>{p.label}</div>
              <div className="tiny faint">{p.aspect} · {p.short === 1080 ? (p.aspect === "16:9" ? "1920×1080" : p.aspect === "9:16" ? "1080×1920" : "1080p") : `${p.short}p`}</div>
            </button>
          );
        })}
      </div>
      <h3 style={{ margin: "22px 0 10px" }}>Exports for this project</h3>
      {st.exports.length === 0 ? <div className="small faint">None yet.</div> : (
        <div className="exports-list">
          {st.exports.map((e: ExportItem) => {
            const j = progress(e);
            return (
              <div key={e.id}>
                <ExportRow e={e} onWatch={setWatch} />
                {j && <div className={`progress ${j.status === "queued" ? "indeterminate" : ""}`} style={{ margin: "6px 10px 0" }}><i style={{ width: `${j.progress * 100}%` }} /></div>}
              </div>
            );
          })}
        </div>
      )}
      {watch && <WatchModal e={watch} onClose={() => setWatch(null)} />}
    </Modal>
  );
}
