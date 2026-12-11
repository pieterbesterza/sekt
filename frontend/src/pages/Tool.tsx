import { useEffect, useRef, useState } from "react";
import { Link, useParams } from "react-router-dom";
import { abs, api, put } from "../api";
import { FREE_TOOLS, toolBySlug } from "../landing/tools";
import { useTitle } from "../title";
import { LandingFooter, LandingNav, PageBackdrop } from "./Landing";
import NotFound from "./NotFound";
import "../landing/landing.css";

type Info = { left_today: number; busy: boolean; max_seconds: number; short_side: number; max_mb: number };
type Run = { run: string; status: string; error: string; progress: number; message: string; video: string | null; trimmed: boolean };
type Phase = { k: "idle" } | { k: "upload"; f: number } | { k: "run"; r: Run } | { k: "done"; r: Run } | { k: "error"; msg: string };

/** /tools/<slug>: one free edit, no account. The result carries the SEKT mark; longer or clean needs an account. */
export default function Tool() {
  const { slug = "" } = useParams();
  const t = toolBySlug(slug);
  useTitle(t ? `${t.short}: free online tool` : "Not found");
  useEffect(() => {
    if (!t) return;
    const meta = document.querySelector('meta[name="description"]');
    const before = meta?.getAttribute("content") ?? "";
    meta?.setAttribute("content", t.description);
    return () => { meta?.setAttribute("content", before); };
  }, [t]);
  const [info, setInfo] = useState<Info | null>(null);
  const [phase, setPhase] = useState<Phase>({ k: "idle" });
  const [rights, setRights] = useState(false);
  const [over, setOver] = useState(false);
  const input = useRef<HTMLInputElement>(null);
  const timer = useRef<number>();

  const loadInfo = () => api<Info>(`/api/tools/${slug}`).then(setInfo).catch(() => setInfo(null));
  useEffect(() => { setPhase({ k: "idle" }); loadInfo(); return () => window.clearTimeout(timer.current); }, [slug]); // eslint-disable-line react-hooks/exhaustive-deps

  const poll = (run: string) => {
    api<Run>(`/api/tools/runs/${run}`).then((r) => {
      if (r.status === "done") { setPhase({ k: "done", r }); loadInfo(); return; }
      if (r.status === "failed") { setPhase({ k: "error", msg: r.error || "That didn't work. Try another clip." }); loadInfo(); return; }
      setPhase({ k: "run", r });
      timer.current = window.setTimeout(() => poll(run), 2000);
    }).catch((e) => setPhase({ k: "error", msg: e.message }));
  };

  const start = async (file: File | undefined) => {
    if (!file) return;
    if (!rights) return setPhase({ k: "error", msg: "Tick the box first: the video is yours, or you have permission to use it." });
    if (!file.type.startsWith("video/")) return setPhase({ k: "error", msg: "That isn't a video file. Try an MP4, MOV or WebM." });
    try {
      setPhase({ k: "upload", f: 0 });
      const r = await api<{ run: string; upload: { url: string; headers: Record<string, string> } }>(`/api/tools/${slug}/runs`, {
        body: { filename: file.name, size: file.size, content_type: file.type, rights: true },
      });
      await put(r.upload.url, file, r.upload.headers || {}, (f) => setPhase({ k: "upload", f })).promise;
      const s = await api<Run>(`/api/tools/runs/${r.run}/start`, { method: "POST" });
      setPhase({ k: "run", r: s });
      poll(r.run);
    } catch (e: any) {
      setPhase({ k: "error", msg: e.message || "The upload didn't work. Try again." });
      loadInfo();
    }
  };

  if (!t) return <NotFound />;
  const out = !!info && (info.busy || info.left_today <= 0);
  const working = phase.k === "upload" || phase.k === "run";
  return (
    <div className="public lp">
      <PageBackdrop />
      <LandingNav />
      <main>
        <section className="lp-tool" aria-labelledby="tool-h">
          <p className="lp-tool-kicker">Free tool · no sign-up</p>
          <h1 id="tool-h">{t.title}</h1>
          <p className="lp-uc-lead">{t.lead}</p>

          <div className="lp-tool-box">
            {phase.k === "done" ? (
              <div className="lp-tool-result">
                <video src={abs(phase.r.video)} controls playsInline autoPlay muted preload="metadata" />
                <div className="lp-tool-after">
                  <h2>Here it is.</h2>
                  {phase.r.trimmed && <p className="lp-note">We used the first {info?.max_seconds ?? 60} seconds.</p>}
                  <div className="lp-actions" style={{ marginTop: 20 }}>
                    <a className="lp-btn primary" href={abs(`${phase.r.video}?download=1`)} download>Download</a>
                    <button className="lp-btn" onClick={() => setPhase({ k: "idle" })}>Do another</button>
                  </div>
                  <div className="lp-tool-up">
                    <b>Want it longer, in 1080p, without the mark?</b>
                    <p>Sign up free: whole videos, every edit at once, and an AI editor you can just tell what you want.</p>
                    <Link className="lp-btn sm primary" to="/signup">Sign up free</Link>
                  </div>
                </div>
              </div>
            ) : working ? (
              <div className="lp-tool-work" aria-live="polite">
                <b>{phase.k === "upload" ? `Uploading… ${Math.round(phase.f * 100)}%` : phase.r.message || "In the queue"}</b>
                <div className={`progress ${phase.k === "run" && phase.r.status === "queued" ? "indeterminate" : ""}`}>
                  <i style={{ width: `${(phase.k === "upload" ? phase.f : phase.r.progress) * 100}%` }} />
                </div>
                <p className="lp-note">Usually under a minute. Keep this tab open.</p>
              </div>
            ) : (
              <>
                <label className="lp-tool-rights">
                  <input type="checkbox" checked={rights} onChange={(e) => setRights(e.target.checked)} />
                  <span>This video is mine, or I have permission to use it.</span>
                </label>
                <div className={`lp-drop ${over ? "on" : ""}`}
                  onDragOver={(e) => { e.preventDefault(); setOver(true); }} onDragLeave={() => setOver(false)}
                  onDrop={(e) => { e.preventDefault(); setOver(false); if (!out) start(e.dataTransfer.files[0]); }}>
                  <button className="lp-btn primary" disabled={out} onClick={() => (rights ? input.current?.click()
                    : setPhase({ k: "error", msg: "Tick the box first: the video is yours, or you have permission to use it." }))}>Choose a video</button>
                  <span className="lp-drop-note">{t.does}. Works on {t.needs}. Or drop it here.</span>
                  <input ref={input} type="file" accept="video/*" hidden onChange={(e) => { start(e.target.files?.[0]); e.target.value = ""; }} />
                </div>
                {phase.k === "error" && <p className="lp-tool-err" role="alert">{phase.msg}</p>}
                <p className="lp-note">
                  {out ? (info?.busy ? "The free tools are busy today. " : "That's your free runs for today. ")
                    : `Up to ${info?.max_seconds ?? 60} seconds and ${info?.max_mb ?? 500} MB · ${info?.short_side ?? 720}p · a small SEKT mark · ${info ? `${info.left_today} left today` : "3 a day"}. `}
                  {out && <Link to="/signup">Sign up free to keep going.</Link>}
                </p>
              </>
            )}
          </div>
        </section>

        <nav className="lp-tool-more" aria-label="More free tools">
          <h2>More free tools</h2>
          <ul>
            {FREE_TOOLS.filter((x) => x.slug !== t.slug).map((x) => (
              <li key={x.slug}><Link to={`/tools/${x.slug}`}><b>{x.short}</b><span>{x.does}</span></Link></li>
            ))}
          </ul>
        </nav>
      </main>
      <LandingFooter />
    </div>
  );
}
