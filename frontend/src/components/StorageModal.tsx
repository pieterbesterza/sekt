import { useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { api, fmtBytes } from "../api";
import { useApp } from "../App";
import { useConfirm } from "./Confirm";
import { Icon } from "./Icon";
import Modal from "./Modal";

type Row = { id: string; name: string; uploads: number; previews: number; exports: number; total: number; exports_count: number };
type Usage = { used: number; limit: number; uploads: number; previews: number; exports: number; other: number; unused: number; projects: Row[] };

const PARTS = [["uploads", "Uploads", "su-up"], ["exports", "Exports", "su-ex"], ["previews", "Previews", "su-pr"]] as const;

/** What's using storage and one-click ways to free it: leftover files nothing uses, old previews (both always
 *  safe), a project's exports, or a whole project. */
export default function StorageModal({ onClose, onChange }: { onClose: () => void; onChange?: () => void }) {
  const { toast } = useApp();
  const [dialog, ask] = useConfirm();
  const [u, setU] = useState<Usage | null>(null);
  const [busy, setBusy] = useState("");

  useEffect(() => {
    api<Usage>("/api/storage").then(setU).catch((e) => toast(e.message, "error"));
  }, [toast]);

  const run = async (key: string, fn: () => Promise<Usage & { freed?: number }>, done: (r: Usage & { freed?: number }) => string) => {
    setBusy(key);
    try {
      const r = await fn();
      setU(r);
      toast(done(r), "ok");
      onChange?.();
    } catch (e: any) {
      toast(e.message, "error");
    } finally {
      setBusy("");
    }
  };
  const clearPreviews = () => run("previews", () => api("/api/storage/clear-previews", { method: "POST" }),
    (r) => `Freed ${fmtBytes(r.freed ?? 0)}`);
  const clearUnused = () => run("unused", () => api("/api/storage/clear-unused", { method: "POST" }),
    (r) => `Freed ${fmtBytes(r.freed ?? 0)}`);
  const clearExports = async (p: Row) => {
    if (!(await ask({ title: `Delete the exports of “${p.name}”?`, body: "The finished video files and their share links go. Your edit stays, so you can export again any time.", confirm: `Delete ${fmtBytes(p.exports)}`, danger: true }))) return;
    run(`ex-${p.id}`, () => api(`/api/projects/${p.id}/clear-exports`, { method: "POST" }), (r) => `Freed ${fmtBytes(r.freed ?? 0)}`);
  };
  const deleteProject = async (p: Row) => {
    if (!(await ask({ title: `Delete “${p.name}”?`, body: "Its uploads, versions and exports are deleted for good. This can't be undone.", confirm: "Delete project", danger: true }))) return;
    run(`pj-${p.id}`, async () => {
      await api(`/api/projects/${p.id}`, { method: "DELETE" });
      return api<Usage>("/api/storage");
    }, () => `Deleted “${p.name}” and freed ${fmtBytes(p.total)}`);
  };

  const pct = (n: number) => (u && u.limit ? Math.min(100, (n / u.limit) * 100) : 0);
  const full = u ? u.used / Math.max(u.limit, 1) : 0;
  return (
    <Modal onClose={onClose} wide>
      <div className="row"><Icon name="database" /><h2 className="grow">Storage</h2>{u && full >= 0.9 && <span className="chip amber">Almost full</span>}</div>
      {!u ? <div style={{ padding: 30, display: "grid", placeItems: "center" }}><span className="spinner" /></div> : (
        <>
          <div className="storage-head">
            <div><b>{fmtBytes(u.used)}</b> <span className="muted">of {fmtBytes(u.limit)} used</span></div>
            <span className="small faint">{fmtBytes(Math.max(0, u.limit - u.used))} free</span>
          </div>
          <div className="storage-stack" role="img" aria-label={`${fmtBytes(u.used)} of ${fmtBytes(u.limit)} used`}>
            {PARTS.map(([k, , cls]) => <i key={k} className={cls} style={{ width: `${pct(u[k])}%` }} />)}
            <i className="su-ot" style={{ width: `${pct(u.other + (u.unused ?? 0))}%` }} />
          </div>
          <div className="storage-legend tiny">
            {PARTS.map(([k, label, cls]) => <span key={k}><i className={cls} /> {label} {fmtBytes(u[k])}</span>)}
            {(u.unused ?? 0) + u.other > 0 && <span><i className="su-ot" /> Other {fmtBytes((u.unused ?? 0) + u.other)}</span>}
          </div>

          {(u.unused ?? 0) > 0 && (
            <div className="storage-quick">
              <div className="grow">
                <b>Clear unused files</b>
                <div className="small muted">Files left over from deleted clips and projects, e.g. an upload that finished after you removed it. Nothing uses them.</div>
              </div>
              <button className="btn primary" disabled={!!busy} onClick={clearUnused}>
                {busy === "unused" ? <span className="spinner" /> : <Icon name="broom" size={15} />} Free {fmtBytes(u.unused)}
              </button>
            </div>
          )}

          <div className="storage-quick">
            <div className="grow">
              <b>Clear old previews</b>
              <div className="small muted">Preview renders of earlier versions. Safe to clear: they're made again for free if you open that version.</div>
            </div>
            <button className="btn primary" disabled={!!busy || u.previews < 1} onClick={clearPreviews}>
              {busy === "previews" ? <span className="spinner" /> : <Icon name="broom" size={15} />} {u.previews ? `Free up to ${fmtBytes(u.previews)}` : "Nothing to clear"}
            </button>
          </div>

          <div className="section-head" style={{ marginTop: 16 }}><h3>By project</h3><span className="tiny faint">Biggest first</span></div>
          <div className="modal-scroll storage-list">
            {!u.projects.length && <div className="small faint">No projects yet.</div>}
            {u.projects.map((p) => (
              <div key={p.id} className="storage-row">
                <div className="grow" style={{ minWidth: 0 }}>
                  <div className="row" style={{ gap: 8 }}>
                    <Link to={`/p/${p.id}`} className="ellipsis" style={{ fontWeight: 600 }} onClick={onClose}>{p.name}</Link>
                    <span className="grow" /><b className="small nowrap">{fmtBytes(p.total)}</b>
                  </div>
                  <div className="storage-mini" aria-hidden="true">
                    {PARTS.map(([k, , cls]) => <i key={k} className={cls} style={{ width: `${p.total ? (p[k] / p.total) * 100 : 0}%` }} />)}
                  </div>
                  <div className="tiny faint">uploads {fmtBytes(p.uploads)} · exports {fmtBytes(p.exports)} · previews {fmtBytes(p.previews)}</div>
                </div>
                <div className="storage-actions">
                  <button className="btn sm ghost" disabled={!!busy || p.exports < 1} onClick={() => clearExports(p)} title="Delete this project's exported videos">
                    {busy === `ex-${p.id}` ? <span className="spinner" /> : <Icon name="film" size={14} />} <span className="hide-sm">Exports</span>
                  </button>
                  <button className="btn sm ghost danger" disabled={!!busy} onClick={() => deleteProject(p)} title="Delete the whole project">
                    {busy === `pj-${p.id}` ? <span className="spinner" /> : <Icon name="trash" size={14} />}
                  </button>
                </div>
              </div>
            ))}
          </div>
          <p className="tiny faint" style={{ marginTop: 12 }}>Original uploads are removed automatically after a while (7 days on Free, 30 on paid plans), so download your exports. Need more room? <Link to="/pricing" onClick={onClose}>Paid plans</Link> include more storage.</p>
        </>
      )}
      {dialog}
    </Modal>
  );
}
