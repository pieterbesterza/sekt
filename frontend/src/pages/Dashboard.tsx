import { useCallback, useEffect, useMemo, useState } from "react";
import { Link, useNavigate } from "react-router-dom";
import { abs, api, fmtBytes, fmtDur, timeAgo } from "../api";
import { useApp } from "../App";
import { Icon } from "../components/Icon";
import { DashboardUpsell } from "../components/Upsell";
import { StyleGrid, useStyles } from "../editor/Styles";
import { useConfirm } from "../components/Confirm";
import Modal from "../components/Modal";

type Card = {
  id: string; name: string; thumb: string | null; clips: number; ready: number; analyzing: number; versions: number;
  current_version: number; duration: number; exports: number; updated_at: string; raw_seconds: number; style?: string | null;
};
export type ExportItem = {
  id: string; project_id: string; project_name: string; version: number; preset: string; preset_label: string;
  status: string; duration: number; width: number; height: number; size_bytes: number; render_seconds: number;
  created_at: string; file: string | null; watch: string | null; thumb: string | null; job_id: string;
  share_token?: string | null;
};
type Dash = {
  stats: { projects: number; clips: number; raw_minutes: number; exports: number; exported_minutes: number;
    storage_bytes: number; storage_limit: number; avg_render_seconds: number };
  projects: Card[]; exports: ExportItem[]; jobs: any[];
  system: { ffmpeg: boolean; planner: string; music_tracks: number; backend: string };
};

export default function Dashboard({ view }: { view: "home" | "exports" }) {
  const { me, toast } = useApp();
  const nav = useNavigate();
  const [d, setD] = useState<Dash | null>(null);
  const [creating, setCreating] = useState(false);
  const [style, setStyle] = useState<string | null>(null);
  const [name, setName] = useState("");
  const [watch, setWatch] = useState<ExportItem | null>(null);
  const [share, setShare] = useState<ExportItem | null>(null);
  const [q, setQ] = useState("");
  const [sort, setSort] = useState<"recent" | "name" | "longest">(() => {
    try { return (localStorage.getItem("sekt-dash-sort") as any) || "recent"; } catch { return "recent"; }
  });
  const [dialog, confirm] = useConfirm();
  const styles = useStyles();
  const styleName = (id?: string | null) => styles.find((x) => x.id === id)?.name;

  useEffect(() => {
    document.title = view === "exports" ? "Exports · SEKT" : "Dashboard · SEKT";
  }, [view]);

  const load = useCallback(() => api<Dash>("/api/dashboard").then(setD).catch((e) => toast(e.message, "error")), [toast]);
  useEffect(() => {
    load();
    const t = setInterval(load, 4000);
    return () => clearInterval(t);
  }, [load]);

  const create = async () => {
    try {
      const p = await api<Card>("/api/projects", { body: { name: name.trim() || "Untitled project", style } });
      nav(`/p/${p.id}`);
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
  const greet = hour < 12 ? "Good morning" : hour < 18 ? "Good afternoon" : "Good evening";
  const s = d?.stats;

  return (
    <>
      <div className="topbar">
        <div className="grow">
          <h1>{view === "exports" ? "Your exports" : <>{greet}{me?.name ? `, ${me.name}` : ""}</>}</h1>
          <div className="muted" style={{ marginTop: 2 }}>
            {view === "exports" ? "Every finished video, ready to upload to YouTube, TikTok or Instagram." : "Turn raw footage into finished videos by describing what you want."}
          </div>
        </div>
        <button className="btn primary" onClick={() => setCreating(true)}><Icon name="plus" /> New project</button>
      </div>

      {view === "home" && <DashboardUpsell />}

      {d && !d.system.ffmpeg && (
        <div className="err" style={{ marginBottom: 16 }}>
          ffmpeg isn't installed, so uploads can't be analysed or rendered. Run <span className="mono">sudo apt install -y ffmpeg</span> and restart.
        </div>
      )}

      {view === "home" && d && (d.projects.length === 0 || d.stats.exports === 0) && (
        <div className="glass pad onboarding">
          <h2>Get your first video in three steps</h2>
          <div className="steps3">
            <Step done={d.projects.length > 0} n={1} title="Create a project & upload" body="Drop in your raw clips. SEKT watches them and finds the good bits." onClick={() => setCreating(true)} />
            <Step done={d.stats.exports > 0} n={2} title="Say what you want" body="“Make it vertical”, “add captions”, “make it 30 seconds”. Changes show up instantly." />
            <Step done={d.stats.exports > 0} n={3} title="Export" body="“Export for TikTok”, YouTube, Shorts or Reels, ready to upload." />
          </div>
        </div>
      )}

      {view === "home" && (
        <div className="stats">
          <Stat icon="layers" label="Projects" value={s ? String(s.projects) : "–"} sub={s ? `${s.clips} clips uploaded` : ""} glow="rgba(139,92,246,.35)" />
          <Stat icon="clock" label="Raw footage" value={s ? `${s.raw_minutes}m` : "–"} sub="analysed and indexed" glow="rgba(34,211,238,.3)" />
          <Stat icon="film" label="Videos exported" value={s ? String(s.exports) : "–"} sub={s ? `${s.exported_minutes} min of finished video` : ""} glow="rgba(244,114,182,.3)" />
          <div className="glass stat" style={{ ["--glow" as any]: "rgba(52,211,153,.25)" }}>
            <div className="label"><Icon name="database" size={15} /> Storage</div>
            <div className="value">{s ? fmtBytes(s.storage_bytes) : "–"}</div>
            {s && <div className="progress storage-bar" style={{ marginTop: 8 }}><i style={{ width: `${Math.min(100, (s.storage_bytes / s.storage_limit) * 100)}%` }} /></div>}
            <div className="sub" style={{ marginTop: 6 }}>{s ? `of ${fmtBytes(s.storage_limit)}` : ""}</div>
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
              <div className="glass new-card" onClick={() => setCreating(true)}>
                <div className="col" style={{ alignItems: "center" }}><Icon name="plus" size={26} /><div style={{ fontWeight: 600 }}>New project</div><div className="small faint">Upload clips and describe your edit</div></div>
              </div>
              {projects.map((p) => (
                <div key={p.id} className="glass pcard" onClick={() => nav(`/p/${p.id}`)}>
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
                          {styleName(p.style) && <span className="chip tiny violet">{styleName(p.style)}</span>}
                          {p.duration > 0 && <span className="chip tiny">{fmtDur(p.duration)} edit</span>}
                          <span className="tiny faint">edited {timeAgo(p.updated_at)}</span>
                        </div>
                      </div>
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
                {(view === "home" ? d.exports.slice(0, 6) : d.exports).map((e) => <ExportRow key={e.id} e={e} onWatch={setWatch} onShare={setShare} />)}
              </div>
            )}
          </div>
          {view === "home" && d && (
            <div className="glass pad small">
              <div className="section-head"><h3>System</h3><Icon name="cpu" /></div>
              <div className="col" style={{ gap: 8 }}>
                <div className="row"><span className={`dot ${d.system.ffmpeg ? "green" : "red"}`} /> Video engine (ffmpeg) <span className="grow" /> <span className="faint">{d.system.ffmpeg ? "ready" : "missing"}</span></div>
                <div className="row"><span className={`dot ${["claude_cli", "credits"].includes(d.system.planner) ? "green" : "amber"}`} /> AI editing <span className="grow" /><span className="faint">{d.system.planner === "credits" ? <Link to="/settings">{me?.credits?.total ?? 0} credits</Link> : d.system.planner === "claude_cli" ? "Claude CLI (dev)" : <Link to="/pricing">coming soon</Link>}</span></div>
                <div className="row"><span className={`dot ${d.system.music_tracks ? "green" : "amber"}`} /> Music library <span className="grow" /><span className="faint">{d.system.music_tracks} tracks</span></div>
                {s && s.avg_render_seconds > 0 && <div className="row"><span className="dot green" /> Avg export time <span className="grow" /><span className="faint">{fmtDur(s.avg_render_seconds)}</span></div>}
              </div>
            </div>
          )}
        </aside>
      </div>

      {creating && (
        <Modal onClose={() => setCreating(false)} wide>
          <h2>New project</h2>
          <div className="muted small" style={{ margin: "4px 0 16px" }}>Give it a name and pick what you're making. You'll upload clips on the next screen, and SEKT makes a first cut in that style.</div>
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
      {watch && <WatchModal e={watch} onClose={() => setWatch(null)} />}
      {share && <ShareModal e={share} onClose={() => { setShare(null); load(); }} />}
      {dialog}
    </>
  );
}

function Step({ done, n, title, body, to, onClick }: { done: boolean; n: number; title: string; body: string; to?: string; onClick?: () => void }) {
  const inner = (
    <>
      <span className={`step-n ${done ? "done" : ""}`}>{done ? <Icon name="check" size={14} /> : n}</span>
      <div><div style={{ fontWeight: 650 }}>{title}</div><div className="small muted">{body}</div></div>
    </>
  );
  if (to && !done) return <Link className="step-item" to={to}>{inner}</Link>;
  if (onClick && !done) return <button className="step-item" onClick={onClick}>{inner}</button>;
  return <div className={`step-item ${done ? "is-done" : ""}`}>{inner}</div>;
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

export function ExportRow({ e, onWatch, onShare }: { e: ExportItem; onWatch: (e: ExportItem) => void; onShare?: (e: ExportItem) => void }) {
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
          <a className="btn sm icon primary" title="Download MP4" href={abs(e.file)}><Icon name="download" size={15} /></a>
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
        {e.file && <a className="btn primary sm" href={abs(e.file)}><Icon name="download" size={15} /> Download</a>}
        <button className="btn sm icon ghost" onClick={onClose}><Icon name="x" /></button>
      </div>
      <video src={abs(e.watch)} controls autoPlay playsInline style={{ width: "100%", maxHeight: "72vh", borderRadius: 12, background: "#000" }} />
    </Modal>
  );
}

/** A private watch link for clients or friends: no sign-in needed, expires after 30 days, can be turned off. */
export function ShareModal({ e, onClose }: { e: ExportItem; onClose: () => void }) {
  const { toast } = useApp();
  const [token, setToken] = useState<string | null>(e.share_token ?? null);
  const [expires, setExpires] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const url = token ? `${location.origin}/w/${token}` : "";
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
