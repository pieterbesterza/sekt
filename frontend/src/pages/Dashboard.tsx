import { useCallback, useEffect, useMemo, useState } from "react";
import { useNavigate } from "react-router-dom";
import { abs, api, fmtBytes, fmtDur, timeAgo, NO_POSTER } from "../api";
import { useApp } from "../App";
import { saveTutorial, startSample, startTutorial } from "../tutorial";
import { Icon } from "../components/Icon";
import { DashboardUpsell } from "../components/Upsell";
import { StyleGrid, useStyles } from "../editor/Styles";
import { useConfirm } from "../components/Confirm";
import Modal from "../components/Modal";
import PostModal from "../components/PostModal";
import StorageModal from "../components/StorageModal";
import { SaveVideo, SendVideo } from "../components/SaveVideo";
import { NewVideoFab } from "../components/AppShell";
import { PUBLIC_ORIGIN, RESUME_EVENT, isApp } from "../native";
import { AdventBanner } from "../holiday/Banner";
import { useHoliday } from "../holiday/advent";

type Card = {
  id: string; name: string; thumb: string | null; clips: number; ready: number; analyzing: number; versions: number;
  current_version: number; duration: number; exports: number; updated_at: string; raw_seconds: number; style?: string | null;
  aspect?: string | null; sample?: boolean;
};
export type ExportItem = {
  id: string; project_id: string; project_name: string; version: number; preset: string; preset_label: string;
  status: string; duration: number; width: number; height: number; size_bytes: number; render_seconds: number;
  created_at: string; file: string | null; watch: string | null; thumb: string | null; job_id: string;
  share_token?: string | null; showcase?: string | null;
};
type Dash = {
  stats: { projects: number; clips: number; raw_minutes: number; exports: number; exported_minutes: number;
    storage_bytes: number; storage_limit: number; avg_render_seconds: number };
  projects: Card[]; exports: ExportItem[]; jobs: any[];
  videos_this_month?: number;
  make_another?: { from: string; style: string | null; style_name: string | null; brand: boolean } | null;
  system: { ffmpeg: boolean; planner: string; music_tracks: number; backend: string };
};

export default function Dashboard({ view }: { view: "home" | "exports" }) {
  const { me, toast, reloadMe } = useApp();
  const nav = useNavigate();
  const [d, setD] = useState<Dash | null>(null);
  const [creating, setCreating] = useState(false);
  const [style, setStyle] = useState<string | null>(null);
  const [name, setName] = useState("");
  const [watch, setWatch] = useState<ExportItem | null>(null);
  const [share, setShare] = useState<ExportItem | null>(null);
  const [post, setPost] = useState<ExportItem | null>(null);
  const [q, setQ] = useState("");
  const [storageOpen, setStorageOpen] = useState(false);
  const [sort, setSort] = useState<"recent" | "name" | "longest">(() => {
    try { return (localStorage.getItem("sekt-dash-sort") as any) || "recent"; } catch { return "recent"; }
  });
  const [dialog, confirm] = useConfirm();
  const styles = useStyles();
  const styleName = (id?: string | null) => styles.find((x) => x.id === id)?.name;

  useEffect(() => {
    document.title = view === "exports" ? "Exports · SEKT" : "Dashboard · SEKT";
  }, [view]);

  // offline, the 4-second refresh fails quietly (the offline bar says it) instead of stacking up error messages
  const load = useCallback(() => api<Dash>("/api/dashboard").then(setD).catch((e) => navigator.onLine && toast(e.message, "error")), [toast]);
  useEffect(() => {
    load();
    const t = setInterval(load, 4000);
    window.addEventListener(RESUME_EVENT, load);
    return () => { clearInterval(t); window.removeEventListener(RESUME_EVENT, load); };
  }, [load]);

  const create = async () => {
    try {
      const p = await api<Card>("/api/projects", { body: { name: name.trim() || "Untitled project", style } });
      nav(`/p/${p.id}`);
    } catch (e: any) {
      toast(e.message, "error");
    }
  };

  const [starting, setStarting] = useState(false);
  const beginGuide = async () => {
    setStarting(true);
    try {
      const to = await startTutorial();
      await reloadMe();
      nav(to);
    } catch (e: any) {
      toast(e.message, "error");
      setStarting(false);
    }
  };
  const [sampling, setSampling] = useState(false);
  const trySample = async (guide: boolean) => {
    setSampling(true);
    try {
      const to = await startSample(guide);
      if (guide) await reloadMe();
      nav(to);
    } catch (e: any) {
      toast(e.message, "error");
      setSampling(false);
    }
  };
  const [another, setAnother] = useState(false);
  const makeAnother = async () => {
    const m = d?.make_another;
    if (!m || another) return;
    setAnother(true);
    try {
      const p = await api<Card>("/api/projects", { body: { name: "Untitled project", style: m.style } });
      nav(`/p/${p.id}`);
    } catch (e: any) {
      toast(e.message, "error");
      setAnother(false);
    }
  };
  const [recut, setRecut] = useState<Card | null>(null);
  const skipGuide = async () => {
    try {
      await saveTutorial("skipped");
      await reloadMe();
      toast("You can open the guide any time from Settings.");
    } catch (e: any) {
      toast(e.message, "error");
    }
  };

  const del = async (p: Card) => {
    if (!(await confirm({ title: `Delete “${p.name}”?`, body: "The project, its clips, versions and exports are deleted. This can't be undone.", confirm: "Delete project", danger: true }))) return;
    await api(`/api/projects/${p.id}`, { method: "DELETE" });
    toast("Project deleted");
    load();
  };

  const projects = useMemo(() => {
    const term = q.trim().toLowerCase();
    const list = (d?.projects ?? []).filter((p) => !term || p.name.toLowerCase().includes(term) || (styleName(p.style) ?? "").toLowerCase().includes(term));
    if (sort === "name") list.sort((a, b) => a.name.localeCompare(b.name));
    else if (sort === "longest") list.sort((a, b) => b.duration - a.duration);
    return list;
  }, [d, q, sort, styles]); // eslint-disable-line react-hooks/exhaustive-deps
  const pickSort = (v: typeof sort) => {
    setSort(v);
    try { localStorage.setItem("sekt-dash-sort", v); } catch { /* ignore */ }
  };

  const hour = new Date().getHours();
  const { season, cal } = useHoliday();
  const xmas = season && cal?.phase === "open" ? (cal.day === 25 ? "Merry Christmas" : cal.day === 24 ? "Happy Christmas Eve" : null) : season && cal?.phase === "after" ? "Happy holidays" : null;
  const greet = xmas ?? (hour < 12 ? "Good morning" : hour < 18 ? "Good afternoon" : "Good evening");
  const s = d?.stats;

  return (
    <>
      {!(isApp && view === "exports") && <div className="topbar">
        <div className="grow">
          <h1>{view === "exports" ? "Your exports" : <>{greet}{me?.name ? `, ${me.name}` : ""}</>}</h1>
          <div className="muted" style={{ marginTop: 2 }}>
            {view === "exports" ? "Every finished video, ready to upload to YouTube, TikTok or Instagram." : "Turn raw footage into finished videos by describing what you want."}
          </div>
        </div>
        {!isApp && <button className="btn primary" onClick={() => setCreating(true)}><Icon name="plus" /> New project</button>}
      </div>}
      {isApp && view === "home" && <NewVideoFab onEmpty={() => setCreating(true)} />}
      {view === "home" && !isApp && <AdventBanner />}

      {/* someone who hasn't made anything yet gets the guide, not a sales pitch */}
      {view === "home" && !isApp && d && !(d.projects.length === 0 && !me?.settings?.tutorial) && me?.settings?.tutorial !== "active" && <DashboardUpsell />}

      {d && !d.system.ffmpeg && (
        <div className="err" style={{ marginBottom: 16 }}>
          ffmpeg isn't installed, so uploads can't be analysed or rendered. Run <span className="mono">sudo apt install -y ffmpeg</span> and restart.
        </div>
      )}

      {view === "home" && d && d.projects.length === 0 && !me?.settings?.tutorial && (
        <div className="first-video">
          <div className="grow">
            <h2>Let's make your first video</h2>
            <p>I'll guide you through it on your own clips, or on SEKT's sample footage if you have none to hand. It takes about two minutes.</p>
          </div>
          <div className="row wrap">
            <button className="btn primary" disabled={starting || sampling} onClick={beginGuide}>{starting ? <span className="spinner" style={{ width: 13, height: 13 }} /> : <Icon name="play" size={15} />} Start</button>
            <button className="btn" disabled={starting || sampling} onClick={() => trySample(true)}>{sampling ? <span className="spinner" style={{ width: 13, height: 13 }} /> : <Icon name="film" size={15} />} Try with sample footage</button>
            <button className="btn ghost" onClick={skipGuide}>I'll explore on my own</button>
          </div>
        </div>
      )}

      {view === "home" && !isApp && ( // the app keeps Home to projects; storage lives in Settings
        <div className="stats">
          <Stat icon="layers" label="Projects" value={s ? String(s.projects) : "–"} sub={s ? `${s.clips} ${s.clips === 1 ? "clip" : "clips"} uploaded` : ""} glow="rgba(139,92,246,.35)" />
          <Stat icon="clock" label="Raw footage" value={s ? `${s.raw_minutes}m` : "–"} sub="analysed and indexed" glow="rgba(34,211,238,.3)" />
          <Stat icon="film" label="Videos this month" value={d ? String(d.videos_this_month ?? 0) : "–"} sub={s ? `${s.exports} exported in total · ${s.exported_minutes} min` : ""} glow="rgba(244,114,182,.3)" />
          <div className="glass stat" style={{ ["--glow" as any]: "rgba(52,211,153,.25)" }}>
            <div className="label"><Icon name="database" size={15} /> Storage</div>
            <div className="value">{s ? fmtBytes(s.storage_bytes) : "–"}</div>
            {s && <div className="progress storage-bar" style={{ marginTop: 8 }}><i style={{ width: `${Math.min(100, (s.storage_bytes / s.storage_limit) * 100)}%` }} /></div>}
            <div className="row" style={{ marginTop: 6 }}>
              <div className="sub grow">{s ? `of ${fmtBytes(s.storage_limit)}` : ""}</div>
              <button className="btn sm ghost stat-act" onClick={() => setStorageOpen(true)} title="See what's using space and clear it"><Icon name="broom" size={13} /> Free up</button>
            </div>
          </div>
        </div>
      )}

      <div className={view === "home" ? "dash-grid" : ""}>
        {view === "home" && (
          <section>
            <div className="section-head"><h2>Projects</h2><span className="muted small">{q ? `${projects.length} of ` : ""}{d?.projects.length ?? 0} total</span></div>
            {(d?.projects.length ?? 0) > 3 && (
              <div className="dash-tools">
                <input className="input" type="search" placeholder="Search projects" value={q} onChange={(e) => setQ(e.target.value)} aria-label="Search projects" />
                <select className="input" value={sort} onChange={(e) => pickSort(e.target.value as any)} aria-label="Sort projects">
                  <option value="recent">Recently edited</option><option value="name">Name A–Z</option><option value="longest">Longest video</option>
                </select>
              </div>
            )}
            {q && !projects.length && <div className="small faint" style={{ marginBottom: 12 }}>No projects match “{q}”.</div>}
            <div className="projects">
              {!isApp && <div className="glass new-card" onClick={() => setCreating(true)}>
                <div className="col" style={{ alignItems: "center" }}><Icon name="plus" size={26} /><div style={{ fontWeight: 600 }}>New project</div><div className="small faint">Upload clips and describe your edit</div></div>
              </div>}
              {d?.make_another && !q && (
                <div className="glass another-card" role="button" tabIndex={0} aria-disabled={another}
                  onClick={makeAnother} onKeyDown={(e) => (e.key === "Enter" || e.key === " ") && makeAnother()}>
                  <div className="another-icon">{another ? <span className="spinner" /> : <Icon name="sparkles" size={20} />}</div>
                  <div className="grow">
                    <div style={{ fontWeight: 650 }}>Make another</div>
                    <div className="small muted">
                      {d.make_another.style_name ? <>In the <b>{d.make_another.style_name}</b> style</> : <>Like “{d.make_another.from}”</>}
                      {d.make_another.brand ? ", with your brand kit" : ""}. Add clips and go.
                    </div>
                  </div>
                </div>
              )}
              {d && d.projects.length === 0 && me?.settings?.tutorial && !isApp && (
                <div className="glass another-card" role="button" tabIndex={0} aria-disabled={sampling}
                  onClick={() => !sampling && trySample(false)} onKeyDown={(e) => (e.key === "Enter" || e.key === " ") && !sampling && trySample(false)}>
                  <div className="another-icon">{sampling ? <span className="spinner" /> : <Icon name="film" size={20} />}</div>
                  <div className="grow">
                    <div style={{ fontWeight: 650 }}>Try with sample footage</div>
                    <div className="small muted">Six ready-to-edit clips. No upload, no wait{me?.sample_edit ? ", and the first AI edit is free" : ""}.</div>
                  </div>
                </div>
              )}
              {!d && isApp && [0, 1, 2].map((i) => <div key={i} className="glass pcard skeleton" aria-hidden="true"><div className="thumb" /><div className="body"><i /><i /></div></div>)}
              {projects.map((p, i) => (
                <div key={p.id} className="glass pcard" style={{ ["--i" as any]: Math.min(i, 8) }} onClick={() => nav(`/p/${p.id}`)}>
                  <div className="thumb">
                    {p.thumb ? <img src={abs(p.thumb)} alt="" loading="lazy" /> : <Icon name="film" size={30} />}
                    <span className="badge">
                      {p.analyzing ? <span className="chip amber"><span className="spinner" style={{ width: 10, height: 10 }} /> Analysing {p.analyzing}</span>
                        : p.exports ? <span className="chip green"><Icon name="check" size={12} /> {p.exports} export{p.exports > 1 ? "s" : ""}</span>
                          : p.versions ? <span className="chip violet">v{p.current_version}</span> : <span className="chip">Draft</span>}
                    </span>
                    {p.duration > 0 && <span className="dur">{fmtDur(p.duration)}</span>}
                  </div>
                  <div className="body">
                    <div className="row">
                      <div className="grow">
                        <div className="ellipsis" style={{ fontWeight: 650 }}>{p.name}</div>
                        <div className="small faint">{p.clips} clip{p.clips === 1 ? "" : "s"} · {fmtDur(p.raw_seconds)} raw</div>
                        <div className="pc-meta">
                          {p.sample && <span className="chip tiny">Sample</span>}
                          {styleName(p.style) && <span className="chip tiny violet">{styleName(p.style)}</span>}
                          {p.duration > 0 && <span className="chip tiny">{fmtDur(p.duration)} edit</span>}
                          <span className="tiny faint">edited {timeAgo(p.updated_at)}</span>
                        </div>
                      </div>
                      {p.versions > 0 && <button className="btn sm icon ghost" title="Recut for another platform (free)" aria-label={`Recut ${p.name} for another platform`} onClick={(e) => { e.stopPropagation(); setRecut(p); }}><Icon name="frame" size={15} /></button>}
                      <button className="btn sm icon ghost danger" title="Delete project" onClick={(e) => { e.stopPropagation(); del(p); }}><Icon name="trash" size={15} /></button>
                    </div>
                  </div>
                </div>
              ))}
            </div>
          </section>
        )}

        <aside className="col" style={{ gap: 18 }}>
          {view === "home" && d && d.jobs.length > 0 && (
            <div className="glass pad">
              <div className="section-head"><h3>Working on it</h3><span className="spinner" /></div>
              <div className="col">
                {d.jobs.slice(0, 5).map((j) => (
                  <div key={j.id}>
                    <div className="row small"><span className="grow ellipsis">{j.message || j.kind}</span><span className="faint">{Math.round(j.progress * 100)}%</span></div>
                    <div className={`progress ${j.status === "queued" ? "indeterminate" : ""}`} style={{ marginTop: 5 }}><i style={{ width: `${j.progress * 100}%` }} /></div>
                  </div>
                ))}
              </div>
            </div>
          )}
          <div className="glass pad">
            <div className="section-head"><h3>{view === "home" ? "Latest exports" : "All exports"}</h3><Icon name="yt" /></div>
            {!d?.exports.length ? (
              <div className="empty small">No exports yet. Open a project and say “export for YouTube”.</div>
            ) : (
              <div className="exports-list">
                {(view === "home" ? d.exports.slice(0, 6) : d.exports).map((e) => <ExportRow key={e.id} e={e} onWatch={setWatch} onShare={setShare} onPost={setPost} />)}
              </div>
            )}
          </div>
        </aside>
      </div>

      {storageOpen && <StorageModal onClose={() => setStorageOpen(false)} onChange={load} />}
      {creating && (
        <Modal onClose={() => setCreating(false)} wide>
          <h2>New project</h2>
          <div className="muted small" style={{ margin: "4px 0 16px" }}>Give it a name and pick what you're making. You'll upload clips on the next screen. When they're ready, SEKT asks what you'd like and edits from there.</div>
          <input className="input" autoFocus placeholder="e.g. Cape Town trip, Product launch, Sarah's wedding" value={name}
            onChange={(e) => setName(e.target.value)} onKeyDown={(e) => e.key === "Enter" && create()} />
          <div className="row" style={{ margin: "16px 0 8px" }}><b className="small">What are you making?</b><span className="tiny faint">Optional. You can change it later.</span></div>
          <div className="modal-scroll"><StyleGrid value={style} onPick={(s) => setStyle(style === s ? null : s)} /></div>
          <div className="row" style={{ justifyContent: "flex-end", marginTop: 16 }}>
            <button className="btn ghost" onClick={() => setCreating(false)}>Cancel</button>
            <button className="btn primary" onClick={create}>Create project</button>
          </div>
        </Modal>
      )}
      {recut && <RecutModal p={recut} onClose={() => setRecut(null)} onDone={(id) => nav(`/p/${id}`)} />}
      {watch && <WatchModal e={watch} onClose={() => setWatch(null)} />}
      {share && <ShareModal e={share} onClose={() => { setShare(null); load(); }} />}
      {post && <PostModal e={post} onClose={() => { setPost(null); load(); }} />}
      {dialog}
    </>
  );
}

const ASPECTS = [
  { id: "9:16", where: "TikTok, Reels, Shorts", w: 9, h: 16 },
  { id: "16:9", where: "YouTube", w: 16, h: 9 },
  { id: "1:1", where: "Square posts", w: 1, h: 1 },
  { id: "4:5", where: "Instagram feed", w: 4, h: 5 },
];

/** Recut a finished edit for another platform: a free rule edit (no AI, no credits), saved as a new version. */
function RecutModal({ p, onClose, onDone }: { p: Card; onClose: () => void; onDone: (id: string) => void }) {
  const { toast } = useApp();
  const [busy, setBusy] = useState<string | null>(null);
  const go = async (aspect: string) => {
    setBusy(aspect);
    try {
      await api(`/api/projects/${p.id}/recut`, { body: { aspect } });
      toast(`Recut for ${aspect}. Your earlier cut is still in Versions.`, "ok");
      onDone(p.id);
    } catch (e: any) {
      toast(e.message, "error");
      setBusy(null);
    }
  };
  return (
    <Modal onClose={onClose}>
      <div className="row"><h2 className="grow">Recut for another platform</h2><button className="btn sm icon ghost" onClick={onClose} aria-label="Close"><Icon name="x" /></button></div>
      <div className="muted small" style={{ marginTop: 6 }}>SEKT reframes “{p.name}” to follow the subject. It's free, and your current cut stays as a version.</div>
      <div className="recut-grid">
        {ASPECTS.filter((a) => a.id !== (p.aspect ?? "")).map((a) => (
          <button key={a.id} className="recut-opt" disabled={!!busy} onClick={() => go(a.id)}>
            <span className="recut-frame"><span className="recut-shape" style={{ aspectRatio: `${a.w} / ${a.h}` }}>{busy === a.id && <span className="spinner" style={{ width: 12, height: 12 }} />}</span></span>
            <b className="tc">{a.id}</b>
            <span className="tiny faint">{a.where}</span>
          </button>
        ))}
      </div>
    </Modal>
  );
}

function Stat({ icon, label, value, sub, glow }: { icon: string; label: string; value: string; sub: string; glow: string }) {
  return (
    <div className="glass stat" style={{ ["--glow" as any]: glow }}>
      <div className="label"><Icon name={icon} size={15} /> {label}</div>
      <div className="value">{value}</div>
      <div className="sub">{sub}</div>
    </div>
  );
}

export function ExportRow({ e, onWatch, onShare, onPost }: { e: ExportItem; onWatch: (e: ExportItem) => void; onShare?: (e: ExportItem) => void; onPost?: (e: ExportItem) => void }) {
  const vertical = e.height > e.width;
  return (
    <div className="xrow">
      {e.thumb ? <img className={`xthumb ${vertical ? "v" : ""}`} src={abs(e.thumb)} alt={`${e.project_name} thumbnail`} onClick={() => onWatch(e)} />
        : <div className="xthumb" style={{ display: "grid", placeItems: "center" }}>{e.status === "failed" ? <Icon name="alert" /> : <span className="spinner" />}</div>}
      <div className="grow">
        <div className="ellipsis" style={{ fontWeight: 600 }}>{e.project_name || "Project"} <span className="faint">v{e.version}</span></div>
        <div className="small faint">
          {e.status === "done" ? `${e.preset_label} · ${fmtDur(e.duration)} · ${fmtBytes(e.size_bytes)}`
            : e.status === "failed" ? "Export failed" : e.status === "canceled" ? "Canceled" : `${e.preset_label} · rendering…`}
        </div>
      </div>
      {e.file && (
        <>
          <button className="btn sm icon" title="Watch" onClick={() => onWatch(e)}><Icon name="play" size={14} /></button>
          {onShare && <button className={`btn sm icon ${e.share_token ? "violet-on" : ""}`} title={e.share_token ? "Shared: manage the link" : "Share a link for review"} onClick={() => onShare(e)}><Icon name="share" size={14} /></button>}
          {onPost && <button className={`btn sm icon ${e.showcase ? "violet-on" : ""}`} title="Post it or feature it" onClick={() => onPost(e)}><Icon name="upload" size={14} /></button>}
          <SendVideo className="btn sm icon" url={abs(e.file)} name={e.project_name} version={e.version} />
          <SaveVideo className="btn sm icon primary" title="Download MP4" url={abs(e.file)} name={e.project_name} version={e.version}><Icon name="download" size={15} /></SaveVideo>
        </>
      )}
    </div>
  );
}

export function WatchModal({ e, onClose }: { e: ExportItem; onClose: () => void }) {
  const vertical = e.height > e.width;
  return (
    <Modal onClose={onClose} wide={!vertical}>
      <div className="row" style={{ marginBottom: 12 }}>
        <div className="grow"><h2>{e.project_name} · v{e.version}</h2><div className="small muted">{e.preset_label} · {e.width}×{e.height} · {fmtDur(e.duration)} · rendered in {fmtDur(e.render_seconds)}</div></div>
        {e.file && <SendVideo className="btn sm icon" url={abs(e.file)} name={e.project_name} version={e.version} />}
        {e.file && <SaveVideo className="btn primary sm" url={abs(e.file)} name={e.project_name} version={e.version}><Icon name="download" size={15} /> {isApp ? "Save" : "Download"}</SaveVideo>}
        <button className="btn sm icon ghost" onClick={onClose}><Icon name="x" /></button>
      </div>
      <video src={abs(e.watch)} poster={e.thumb ? abs(e.thumb) : NO_POSTER} preload="metadata" controls autoPlay playsInline style={{ width: "100%", maxHeight: "72vh", borderRadius: 12, background: "#000" }} />
    </Modal>
  );
}

/** A private watch link for clients or friends: no sign-in needed, expires after 30 days, can be turned off. */
export function ShareModal({ e, onClose }: { e: ExportItem; onClose: () => void }) {
  const { toast } = useApp();
  const [token, setToken] = useState<string | null>(e.share_token ?? null);
  const [expires, setExpires] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [info, setInfo] = useState<{ remix: boolean; views: number; signups: number; remixes: number } | null>(null);
  const url = token ? `${PUBLIC_ORIGIN}/w/${token}` : "";
  useEffect(() => {
    if (!token) return setInfo(null);
    api<{ token: string | null; expires_at: string; remix: boolean; views: number; signups: number; remixes: number }>(`/api/exports/${e.id}/share`)
      .then((r) => { if (r.token) { setInfo(r); setExpires(r.expires_at); } }).catch(() => {});
  }, [token, e.id]);
  const setRemix = async (on: boolean) => {
    setInfo((i) => i && { ...i, remix: on });
    try { await api(`/api/exports/${e.id}/share`, { method: "PATCH", body: { remix: on } }); }
    catch (err: any) { setInfo((i) => i && { ...i, remix: !on }); toast(err.message, "error"); }
  };
  const make = async () => {
    setBusy(true);
    try {
      const r = await api<{ token: string; expires_at: string }>(`/api/exports/${e.id}/share`, { method: "POST" });
      setToken(r.token);
      setExpires(r.expires_at);
    } catch (err: any) {
      toast(err.message, "error");
    } finally {
      setBusy(false);
    }
  };
  const revoke = async () => {
    setBusy(true);
    try {
      await api(`/api/exports/${e.id}/share`, { method: "DELETE" });
      setToken(null);
      toast("Link turned off", "ok");
    } finally {
      setBusy(false);
    }
  };
  const copy = async () => {
    try {
      await navigator.clipboard.writeText(url);
      toast("Link copied", "ok");
    } catch {
      toast("Select the link and copy it", "error");
    }
  };
  return (
    <Modal onClose={onClose}>
      <div className="row"><h2 className="grow">Share for review</h2><button className="btn sm icon ghost" onClick={onClose} aria-label="Close"><Icon name="x" /></button></div>
      <div className="muted small" style={{ marginTop: 6 }}>
        Anyone with the link can watch <b>{e.project_name} v{e.version}</b> ({e.preset_label}) without signing in. It stops working after 30 days, or when you turn it off.
      </div>
      {token ? (
        <>
          <div className="share-box">
            <input className="input" readOnly value={url} onFocus={(ev) => ev.target.select()} aria-label="Share link" />
            <button className="btn primary" onClick={copy}>Copy</button>
          </div>
          <label className="share-remix">
            <input type="checkbox" checked={info?.remix ?? true} disabled={!info} onChange={(ev) => setRemix(ev.target.checked)} />
            <span className="grow"><b>Let viewers copy its style</b><span className="tiny faint">They get a "Use this style" button: your pacing and caption look for their own clips. Never your footage.</span></span>
          </label>
          {info && (info.views > 0 || info.signups > 0 || info.remixes > 0) && (
            <div className="share-stats tiny faint">{info.views} view{info.views === 1 ? "" : "s"} · {info.remixes} style cop{info.remixes === 1 ? "y" : "ies"} · {info.signups} sign-up{info.signups === 1 ? "" : "s"} from this link</div>
          )}
          <div className="row" style={{ marginTop: 14 }}>
            <span className="tiny faint grow">{expires ? `Works until ${new Date(expires).toLocaleDateString()}` : "Link is on"}</span>
            {typeof navigator.share === "function" && <button className="btn sm" onClick={() => navigator.share({ title: e.project_name, url }).catch(() => {})}>Send…</button>}
            <button className="btn sm danger" disabled={busy} onClick={revoke}>Turn off link</button>
          </div>
        </>
      ) : (
        <div className="row" style={{ justifyContent: "flex-end", marginTop: 18 }}>
          <button className="btn primary" disabled={busy || e.status !== "done"} onClick={make}>{busy ? <span className="spinner" /> : "Create link"}</button>
        </div>
      )}
    </Modal>
  );
}
