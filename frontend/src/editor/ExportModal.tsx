import { askNotifications } from "../native";
import { useState } from "react";
import { api, downloadJson } from "../api";
import { Link } from "react-router-dom";
import { useApp } from "../App";
import { Icon } from "../components/Icon";
import Modal from "../components/Modal";
import PostModal from "../components/PostModal";
import { ExportRow, ShareModal, WatchModal, type ExportItem } from "../pages/Dashboard";
import type { Job, ProjectState } from "./types";

const LAST_KEY = "sekt-last-preset";
// one of each shape: the vertical file works for TikTok, Shorts and Reels alike, 4:5 for feed posts
const EVERY = ["youtube", "tiktok", "portrait"];
const SHAPES: Record<string, [number, number]> = { "16:9": [48, 27], "9:16": [20, 36], "1:1": [30, 30], "4:5": [27, 34] };
const OPTS_KEY = "sekt-export-options";

// what each plan may pick (the server checks the same rules: backend/app/plans.py and exports.py)
type Opts = { fps: number | null; hq: boolean; codec: "h264" | "hevc"; resolution: "hd" | "4k" };
type Tier = "free" | "creator" | "pro";
const RANK: Record<Tier, number> = { free: 0, creator: 1, pro: 2 };
const NEEDS = { fps60: "creator", hq: "creator", hevc: "creator", "4k": "pro", handoff: "pro" } as const;
const DEFAULTS: Opts = { fps: null, hq: false, codec: "h264", resolution: "hd" };
const HANDOFF = [
  { fmt: "fcpxml", label: "Final Cut Pro", sub: "FCPXML 1.10 · also Resolve" },
  { fmt: "xml", label: "Premiere Pro", sub: "XML · also Resolve" },
  { fmt: "edl", label: "EDL", sub: "CMX3600 · any editor" },
] as const;

function loadOpts(): Opts {
  try { return { ...DEFAULTS, ...JSON.parse(localStorage.getItem(OPTS_KEY) || "{}") }; } catch { return DEFAULTS; }
}

/** One labelled choice in the options row; a choice above the plan shows a lock and explains itself when picked. */
function Choice<T extends string | number | null>({ label, value, options, onPick }: {
  label: string; value: T;
  options: { v: T; label: string; locked?: string }[]; onPick: (v: T, locked?: string) => void;
}) {
  return (
    <div className="xopt">
      <div className="xopt-label tiny faint">{label}</div>
      <div className="seg-toggle" role="radiogroup" aria-label={label}>
        {options.map((o) => (
          <button key={String(o.v)} role="radio" aria-checked={value === o.v} className={value === o.v ? "on" : o.locked ? "locked" : ""}
            onClick={() => onPick(o.v, o.locked)} title={o.locked ? `On ${o.locked}` : undefined}>
            {o.locked && <Icon name="lock" size={11} />}{o.label}
          </button>
        ))}
      </div>
    </div>
  );
}

export default function ExportModal({ st, jobs, onClose, onChange }: { st: ProjectState; jobs: Job[]; onClose: () => void; onChange: () => void }) {
  const { toast, me } = useApp();
  const [watch, setWatch] = useState<ExportItem | null>(null);
  const [share, setShare] = useState<ExportItem | null>(null);
  const [post, setPost] = useState<ExportItem | null>(null);
  const [last, setLast] = useState<string | null>(() => {
    try { return localStorage.getItem(LAST_KEY); } catch { return null; }
  });
  const tier: Tier = me?.plan === "pro" || me?.plan === "creator" ? me.plan : "free";
  const has = (f: keyof typeof NEEDS) => RANK[tier] >= RANK[NEEDS[f]];
  const lockName = (f: keyof typeof NEEDS) => (has(f) ? undefined : NEEDS[f] === "pro" ? "Pro" : "Creator and Pro");
  // a saved choice the plan no longer allows (a lapsed plan) quietly falls back
  const [opts, setOptsRaw] = useState<Opts>(() => {
    const o = loadOpts();
    return { fps: o.fps === 60 && !has("fps60") ? null : o.fps, hq: o.hq && has("hq"), codec: o.codec === "hevc" && has("hevc") ? "hevc" : "h264",
      resolution: o.resolution === "4k" && has("4k") ? "4k" : "hd" };
  });
  const [locked, setLocked] = useState<string | null>(null);
  const setOpt = <K extends keyof Opts>(k: K, v: Opts[K], lock?: string, what?: string) => {
    if (lock) return setLocked(`${what} ${lock === "Pro" ? "is" : "are"} on ${lock}.`);
    setLocked(null);
    const next = { ...opts, [k]: v };
    setOptsRaw(next);
    try { localStorage.setItem(OPTS_KEY, JSON.stringify(next)); } catch { /* ignore */ }
  };
  const summary = [opts.resolution === "4k" ? "4K" : "1080p", opts.fps ? `${opts.fps} fps` : "source frame rate", opts.codec === "hevc" ? "HEVC" : "H.264", opts.hq ? "High quality" : null].filter(Boolean).join(" · ");
  const handoff = async (fmt: string, ext: string) => {
    if (fmt !== "srt" && !has("handoff")) return setLocked("Editor handoff is on Pro.");
    const base = (st.project.name || "SEKT edit").replace(/[^\w\- ]/g, "").trim().replace(/ /g, "-") || "SEKT-edit";
    try { await downloadJson(`/api/projects/${st.project.id}/versions/${st.current_version}/handoff/${fmt}`, `${base}-v${st.current_version}.${ext}`); }
    catch (e: any) { toast(e.message, "error"); }
  };
  const go = async (preset: string, quiet = false) => {
    try {
      await api(`/api/projects/${st.project.id}/export`, { body: { preset, ...opts } });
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
      <div className="muted small" style={{ marginBottom: 14 }}>MP4, loudness set to −14 LUFS (what YouTube and TikTok expect). If the shape differs from your edit, I reframe it around the subject. Long videos render in parts at the same time, so they finish sooner.</div>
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
                <ExportRow e={e} onWatch={setWatch} onShare={setShare} onPost={setPost} />
                {j && <div className={`progress ${j.status === "queued" ? "indeterminate" : ""}`} style={{ margin: "6px 10px 0" }}><i style={{ width: `${j.progress * 100}%` }} /></div>}
              </div>
            );
          })}
        </div>
      </>}
      <div className="xopts">
        <Choice label="Resolution" value={opts.resolution} onPick={(v, l) => setOpt("resolution", v, l, "4K exports")}
          options={[{ v: "hd", label: "1080p" }, { v: "4k", label: "4K", locked: lockName("4k") }]} />
        <Choice label="Frame rate" value={opts.fps} onPick={(v, l) => setOpt("fps", v, l, "60 fps exports")}
          options={[{ v: null, label: "Source" }, { v: 30, label: "30" }, { v: 60, label: "60", locked: lockName("fps60") }]} />
        <Choice label="Quality" value={opts.hq ? "hq" : "std"} onPick={(v, l) => setOpt("hq", v === "hq", l, "High quality exports")}
          options={[{ v: "std", label: "Standard" }, { v: "hq", label: "High", locked: lockName("hq") }]} />
        <Choice label="Codec" value={opts.codec} onPick={(v, l) => setOpt("codec", v, l, "HEVC exports")}
          options={[{ v: "h264", label: "H.264" }, { v: "hevc", label: "HEVC", locked: lockName("hevc") }]} />
      </div>
      <div className="xopt-sum tiny faint" aria-live="polite">
        {locked ? <span className="xopt-lock">{locked} <Link to="/pricing">See plans</Link></span>
          : <><span className="tc">{summary}</span>{opts.fps === null && <> · up to {has("fps60") ? 60 : 30} fps on your plan</>}{opts.resolution === "4k" && <> · never above your footage's own size</>}</>}
      </div>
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
      <div className="handoff">
        <div className="row" style={{ gap: 8, alignItems: "baseline" }}>
          <h3 className="grow" style={{ margin: 0 }}>Editor handoff</h3>
          {!has("handoff") && <span className="chip accent">Pro</span>}
        </div>
        <div className="muted small" style={{ margin: "4px 0 10px" }}>Finish v{st.current_version} in another editor: clips, speed changes, dissolves, b-roll and texts as titles. It points at your original files by name, so keep them in one folder and relink.</div>
        <div className="handoff-list">
          {HANDOFF.map((h) => (
            <button key={h.fmt} className={`handoff-btn ${has("handoff") ? "" : "locked"}`} onClick={() => handoff(h.fmt, h.fmt === "xml" ? "xml" : h.fmt)}>
              <Icon name={has("handoff") ? "download" : "lock"} size={14} />
              <span className="grow"><b>{h.label}</b><span className="tiny faint">{h.sub}</span></span>
            </button>
          ))}
          <button className="handoff-btn" onClick={() => handoff("srt", "srt")}>
            <Icon name="download" size={14} />
            <span className="grow"><b>Captions</b><span className="tiny faint">SRT · free on every plan</span></span>
          </button>
        </div>
      </div>
      {watch && <WatchModal e={watch} onClose={() => setWatch(null)} />}
      {share && <ShareModal e={share} onClose={() => { setShare(null); onChange(); }} />}
      {post && <PostModal e={post} onClose={() => { setPost(null); onChange(); }} />}
    </Modal>
  );
}
