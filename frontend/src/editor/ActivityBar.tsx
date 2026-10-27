import { useEffect } from "react";
import type { Uploading } from "../pages/Editor";
import { Icon } from "../components/Icon";
import type { Job } from "./types";

/** One always-visible line under the editor's top bar: uploads, then analysis, then rendering. On phones the media
 *  panel is collapsed, so without this an upload looked like nothing was happening. */
export default function ActivityBar({ uploads, jobs }: { uploads: Uploading[]; jobs: Job[] }) {
  const active = uploads.filter((u) => !u.error);
  const failed = uploads.filter((u) => u.error);
  const analyzing = jobs.filter((j) => j.kind === "analyze");
  const preview = jobs.find((j) => j.kind === "preview");

  // while uploading: keep the phone's screen on (a sleeping phone kills the upload) and warn before leaving
  useEffect(() => {
    if (!active.length) return;
    let lock: any = null;
    (navigator as any).wakeLock?.request?.("screen").then((l: any) => { lock = l; }).catch(() => {});
    const warn = (e: BeforeUnloadEvent) => { e.preventDefault(); e.returnValue = ""; };
    window.addEventListener("beforeunload", warn);
    return () => {
      window.removeEventListener("beforeunload", warn);
      lock?.release?.().catch?.(() => {});
    };
  }, [active.length > 0]); // eslint-disable-line react-hooks/exhaustive-deps

  let icon = "", text = "", sub = "", pct: number | null = null;
  if (active.length) {
    const p = active.reduce((s, u) => s + u.progress, 0) / active.length;
    icon = "upload";
    text = `Uploading ${active.length} file${active.length > 1 ? "s" : ""} · ${Math.round(p * 100)}%`;
    sub = "Keep this page open until it's done.";
    pct = p;
  } else if (analyzing.length) {
    const running = analyzing.filter((j) => j.status === "running");
    icon = "eye";
    text = `Analysing ${analyzing.length} clip${analyzing.length > 1 ? "s" : ""}`;
    sub = running[0]?.message || "Waiting for the analyser…";
    pct = running.length ? running.reduce((s, j) => s + j.progress, 0) / running.length : null;
  } else if (preview) {
    icon = "film";
    text = preview.status === "queued" ? "Waiting for the renderer…" : "Rendering your preview";
    pct = preview.status === "running" ? preview.progress : null;
  }
  if (!text && !failed.length) return null;
  return (
    <div className="glass activity-bar" role="status" aria-live="polite">
      {text && (
        <div className="row" style={{ gap: 10 }}>
          <span className="spinner" style={{ width: 14, height: 14 }} />
          <Icon name={icon} size={15} />
          <div className="grow" style={{ minWidth: 0 }}>
            <div className="small" style={{ fontWeight: 650 }}>{text}</div>
            {sub && <div className="tiny faint ellipsis">{sub}</div>}
          </div>
        </div>
      )}
      {text && <div className={`progress ${pct === null ? "indeterminate" : ""}`} style={{ marginTop: 8 }}><i style={{ width: `${Math.round((pct ?? 0) * 100)}%` }} /></div>}
      {failed.map((u) => <div key={u.key} className="tiny" style={{ color: "#fecaca", marginTop: 6 }}>{u.name}: {u.error}</div>)}
    </div>
  );
}
