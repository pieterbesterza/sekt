import { useEffect } from "react";
import type { Uploading } from "../pages/Editor";
import { Icon } from "../components/Icon";
import type { Job } from "./types";

/** One compact status in the editor's top bar: uploads, then analysis, then rendering, then exports. On phones
 *  the media panel is often closed, so without this an upload looked like nothing was happening. */
export default function ActivityBar({ uploads, jobs }: { uploads: Uploading[]; jobs: Job[] }) {
  const active = uploads.filter((u) => !u.error);
  const failed = uploads.filter((u) => u.error);
  const analyzing = jobs.filter((j) => j.kind === "analyze");
  const studying = jobs.find((j) => j.kind === "reference");
  const preview = jobs.find((j) => j.kind === "preview");
  const exporting = jobs.filter((j) => j.kind === "export");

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

  let icon = "", text = "", pct: number | null = null;
  if (active.length) {
    pct = active.reduce((s, u) => s + u.progress, 0) / active.length;
    icon = "upload";
    text = `Uploading ${active.length} file${active.length > 1 ? "s" : ""}`;
  } else if (analyzing.length) {
    const running = analyzing.filter((j) => j.status === "running");
    icon = "eye";
    text = `Processing ${analyzing.length} file${analyzing.length > 1 ? "s" : ""}`;
    pct = running.length ? running.reduce((s, j) => s + j.progress, 0) / running.length : null;
  } else if (studying) {
    icon = "eye";
    text = "Copying a video's style";
    pct = studying.status === "running" ? studying.progress : null;
  } else if (preview) {
    icon = "film";
    text = preview.status === "queued" ? "Waiting for the renderer" : "Rendering preview";
    pct = preview.status === "running" ? preview.progress : null;
  } else if (exporting.length) {
    icon = "download";
    text = `Exporting${exporting.length > 1 ? ` ${exporting.length}` : ""}`;
    pct = exporting[0].progress;
  }
  if (!text && !failed.length) return null;
  return (
    <span className="save-state" role="status" aria-live="polite" title={active.length ? "Keep this page open until uploads finish" : undefined}>
      {text ? <>
        <span className="spinner" style={{ width: 12, height: 12 }} />
        <Icon name={icon} size={14} />
        <span className="nowrap hide-sm">{text}</span>
        {pct !== null && <span className="tc">{Math.round(pct * 100)}%</span>}
      </> : <span className="err-text nowrap"><Icon name="alert" size={13} /> {failed.length} upload{failed.length > 1 ? "s" : ""} failed</span>}
    </span>
  );
}
