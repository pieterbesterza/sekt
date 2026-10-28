import { useEffect, useState } from "react";
import { Link, useParams } from "react-router-dom";
import { abs, api, fmtDur } from "../api";

type Shared = { title: string; preset: string; duration: number; width: number; height: number; video: string; poster: string | null; expires_at: string; ref?: string };

/** Public page behind a share link: watch the video (no sign-in), plus a quiet invitation to try SEKT. */
export default function Watch() {
  const { token = "" } = useParams();
  const [v, setV] = useState<Shared | null>(null);
  const [err, setErr] = useState("");
  useEffect(() => {
    api<Shared>(`/api/share/${encodeURIComponent(token)}`).then((r) => {
      setV(r);
      document.title = `${r.title} · shared with SEKT`;
    }).catch((e) => setErr(e.message || "This link doesn't work any more."));
  }, [token]);
  if (err) return (
    <div className="watch-page" style={{ textAlign: "center", paddingTop: 80 }}>
      <h1>Link not available</h1>
      <p className="muted">{err}</p>
      <Link className="btn primary" to="/">Go to SEKT</Link>
    </div>
  );
  if (!v) return <div className="watch-page" style={{ display: "grid", placeItems: "center", minHeight: 300 }}><span className="spinner" /></div>;
  const vertical = v.height > v.width;
  return (
    <div className="watch-page" style={vertical ? { maxWidth: 520 } : undefined}>
      <h1 style={{ marginBottom: 4 }}>{v.title}</h1>
      <div className="small muted" style={{ marginBottom: 14 }}>{v.preset} · {fmtDur(v.duration)}</div>
      <video src={abs(v.video)} poster={v.poster ? abs(v.poster) : undefined} controls playsInline preload="metadata" />
      <div className="glass watch-cta">
        <div className="grow"><b>Made with SEKT</b><div className="small muted">Raw footage in, finished video out. Edit by describing what you want.</div></div>
        {/* a full page load, so the owner's invite code is picked up (main.tsx) */}
        <a className="btn primary" href={v.ref ? `/signup?ref=${encodeURIComponent(v.ref)}` : "/signup"}>Try it free</a>
      </div>
    </div>
  );
}
