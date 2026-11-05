import { askNotifications } from "../native";
import { useState } from "react";
import { api } from "../api";
import { Link } from "react-router-dom";
import { useApp } from "../App";
import { Icon } from "../components/Icon";
import Modal from "../components/Modal";
import { ExportRow, ShareModal, WatchModal, type ExportItem } from "../pages/Dashboard";
import type { Job, ProjectState } from "./types";

const LAST_KEY = "sekt-last-preset";
// one of each shape: the vertical file works for TikTok, Shorts and Reels alike, 4:5 for feed posts
const EVERY = ["youtube", "tiktok", "portrait"];
const SHAPES: Record<string, [number, number]> = { "16:9": [48, 27], "9:16": [20, 36], "1:1": [30, 30], "4:5": [27, 34] };

export default function ExportModal({ st, jobs, onClose, onChange }: { st: ProjectState; jobs: Job[]; onClose: () => void; onChange: () => void }) {
  const { toast, me } = useApp();
  const [watch, setWatch] = useState<ExportItem | null>(null);
  const [share, setShare] = useState<ExportItem | null>(null);
  const [last, setLast] = useState<string | null>(() => {
    try { return localStorage.getItem(LAST_KEY); } catch { return null; }
  });
  const go = async (preset: string, quiet = false) => {
    try {
      await api(`/api/projects/${st.project.id}/export`, { body: { preset } });
      askNotifications(); // "your video is ready", in case they leave the app while it renders
      try { localStorage.setItem(LAST_KEY, preset); } catch { /* ignore */ }
      setLast(preset);
      if (!quiet) toast("Export started", "ok");
      onChange();
      return true;
    } catch (e: any) {
      toast(e.message, "error");
      return false;
    }
  };
  const goAll = async () => {
    let n = 0;
    for (const p of EVERY) if (await go(p, true)) n++;
    if (n) toast(`${n} exports started: wide, vertical and 4:5`, "ok");
  };
  // the preset used last time goes first
  const presets = [...st.presets].sort((a, b) => Number(b.id === last) - Number(a.id === last));
  const progress = (e: ExportItem) => jobs.find((j) => j.id === e.job_id);
  return (
    <Modal onClose={onClose} wide>
      <div className="row" style={{ marginBottom: 4 }}>
        <h2 className="grow">Export v{st.current_version}</h2>
        <button className="btn sm icon ghost" onClick={onClose} aria-label="Close"><Icon name="x" /></button>
      </div>
      <div className="muted small" style={{ marginBottom: 16 }}>Full quality H.264 MP4, loudness set to −14 LUFS (what YouTube and TikTok expect). If the shape differs from your edit, I reframe it around the subject.</div>
      {me?.plan === "free" && (
        <div className="export-badge-note small">
          <span>Free-plan videos carry a small <b>Made with SEKT</b> mark in the corner.</span>
          <Link className="btn sm" to="/pricing">Remove it with Creator</Link>
        </div>
      )}
      {st.exports.length > 0 && <>{/* above the choices: on a phone, progress below them would be off screen */}
        <h3 style={{ margin: "0 0 10px" }}>Exports for this project</h3>
        <div className="exports-list" style={{ marginBottom: 18 }}>
          {st.exports.map((e: ExportItem) => {
            const j = progress(e);
            return (
              <div key={e.id}>
                <ExportRow e={e} onWatch={setWatch} onShare={setShare} />
                {j && <div className={`progress ${j.status === "queued" ? "indeterminate" : ""}`} style={{ margin: "6px 10px 0" }}><i style={{ width: `${j.progress * 100}%` }} /></div>}
              </div>
            );
          })}
        </div>
      </>}
      <div className="presets">
        <button className="preset all" onClick={goAll} title="YouTube 16:9, vertical 9:16 (TikTok, Shorts, Reels) and 4:5 for feeds">
          <div className="row" style={{ gap: 4, marginBottom: 10, alignItems: "flex-end" }}>
            {["16:9", "9:16", "4:5"].map((a) => <div key={a} className="shape" style={{ width: SHAPES[a][0] / 1.6, height: SHAPES[a][1] / 1.6, marginBottom: 0 }} />)}
          </div>
          <div style={{ fontWeight: 650 }}>Every platform</div>
          <div className="tiny faint">3 files in one click</div>
        </button>
        {presets.map((p) => {
          const [w, h] = SHAPES[p.aspect] ?? [40, 24];
          return (
            <button key={p.id} className={`preset ${p.id === last ? "last" : ""}`} onClick={() => go(p.id)}>
              {p.id === last && <div className="last-tag">Last used</div>}
              <div className="shape" style={{ width: w, height: h }} />
              <div style={{ fontWeight: 650 }}>{p.label}</div>
              <div className="tiny faint">{p.aspect} · {p.short === 1080 ? (p.aspect === "16:9" ? "1920×1080" : p.aspect === "9:16" ? "1080×1920" : "1080p") : `${p.short}p`}</div>
            </button>
          );
        })}
      </div>
      {watch && <WatchModal e={watch} onClose={() => setWatch(null)} />}
      {share && <ShareModal e={share} onClose={() => { setShare(null); onChange(); }} />}
    </Modal>
  );
}
