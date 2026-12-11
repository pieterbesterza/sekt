import { useEffect, useState } from "react";
import { Link, useParams } from "react-router-dom";
import { abs, api, fmtDur } from "../api";
import { useApp } from "../App";
import { Icon } from "../components/Icon";
import { REMIX_EVENT, stashRemix } from "../remix";

type Style = { cuts_per_min: number; median_shot: number; captions: "low" | "middle" | "high" | null; word_by_word: boolean; moves: number };
type Shared = {
  title: string; preset: string; duration: number; width: number; height: number; video: string; poster: string | null;
  expires_at: string; ref?: string; remix?: boolean; style?: Style | null;
};

/** The style numbers a visitor sees before copying them: plain words, no jargon. */
function chips(s: Style): string[] {
  const pace = s.cuts_per_min >= 30 ? "Fast cuts" : s.cuts_per_min >= 12 ? "Steady cuts" : "Slow, long shots";
  const out = [`${pace} · ${s.cuts_per_min}/min`];
  if (s.captions) out.push(`${s.word_by_word ? "Word-by-word captions" : "Captions"}, ${s.captions === "middle" ? "centre" : s.captions === "high" ? "top" : "bottom"}`);
  if (s.moves > 0) out.push(`${s.moves} zoom move${s.moves > 1 ? "s" : ""}`);
  return out;
}

/** Public page behind a share link: watch the video (no sign-in), copy its style into your own first project. */
export default function Watch() {
  const { token = "" } = useParams();
  const { me } = useApp();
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
  const signup = v.ref ? `/signup?ref=${encodeURIComponent(v.ref)}` : "/signup";
  const useStyle = () => {
    stashRemix(token);
    if (me?.consent_ok) window.dispatchEvent(new Event(REMIX_EVENT));
    else window.location.href = signup; // a full page load, so the owner's invite code is picked up (main.tsx)
  };
  return (
    <div className="watch-page" style={vertical ? { maxWidth: 520 } : undefined}>
      <h1 style={{ marginBottom: 4 }}>{v.title}</h1>
      <div className="small muted" style={{ marginBottom: 14 }}>{v.preset} · {fmtDur(v.duration)}</div>
      <video src={abs(v.video)} poster={v.poster ? abs(v.poster) : undefined} controls playsInline preload="metadata" />
      {v.remix && v.style ? (
        <div className="glass watch-cta remix-cta">
          <div className="grow">
            <b>Make one like this</b>
            <div className="small muted">Copy how it's edited, not the video. You bring your own clips.</div>
            <div className="remix-chips">{chips(v.style).map((c) => <span key={c} className="chip">{c}</span>)}</div>
          </div>
          <button className="btn primary" onClick={useStyle}><Icon name="wand" size={15} /> Use this style</button>
        </div>
      ) : (
        <div className="glass watch-cta">
          <div className="grow"><b>Made with SEKT</b><div className="small muted">Raw footage in, finished video out. Edit by describing what you want.</div></div>
          <a className="btn primary" href={signup}>Try it free</a>
        </div>
      )}
    </div>
  );
}
