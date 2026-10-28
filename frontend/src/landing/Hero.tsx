import { useEffect, useRef, useState } from "react";
import { Link } from "react-router-dom";
import { Icon } from "../components/Icon";

const BASE = "/landing/clips/";
// c01..c24: stills from the raw gym and city clips (portrait ones are the phone-shot gym clips and city edit frames)
const PORTRAIT = new Set([1, 2, 5, 6, 9, 10, 11, 12, 19, 20, 21, 22, 23, 24]);
export const CLIPS = Array.from({ length: 24 }, (_, i) => `${BASE}c${String(i + 1).padStart(2, "0")}.jpg`);
export const isPortrait = (src: string) => PORTRAIT.has(parseInt(src.slice(-6, -4), 10));

// The generated photograph (Qwen-Image; prompt embedded beside the file) and its chroma-key green screen, measured
// from the pixels: corners tl, tr, br, bl as fractions of the image's width and height.
const BACKDROP = {
  src: "/landing/hero-phone.webp", width: 1664, height: 928, focusX: 0.68,
  screen: [[0.6064, 0.1952], [0.75891, 0.19063], [0.76091, 0.80302], [0.60549, 0.79664]] as [number, number][],
};

function webglOk() {
  try {
    const c = document.createElement("canvas");
    return !!(c.getContext("webgl2") || c.getContext("webgl"));
  } catch {
    return false;
  }
}

/** First screen: the promise on the left, the cutting room floor on the right (a WebGL scene, lazy-loaded). */
export default function Hero() {
  const host = useRef<HTMLDivElement>(null);
  const canvas = useRef<HTMLCanvasElement>(null);
  const gym = useRef<HTMLVideoElement>(null);
  const city = useRef<HTMLVideoElement>(null);
  const kept = useRef<HTMLSpanElement>(null);
  const dropped = useRef<HTMLSpanElement>(null);
  const [mode, setMode] = useState<"loading" | "3d" | "flat">("loading");

  useEffect(() => {
    if (!webglOk()) { setMode("flat"); return; }
    const reduced = matchMedia("(prefers-reduced-motion: reduce)").matches;
    let stop: (() => void) | undefined;
    let dead = false;
    import("./cuttingRoom").then(({ start }) => {
      if (dead || !canvas.current || !host.current) return;
      const vids = [city.current!, gym.current!];
      if (!reduced) vids[0].play().catch(() => {});
      try {
        stop = start({
          canvas: canvas.current, host: host.current, clips: CLIPS, portrait: new Set(CLIPS.filter(isPortrait)), backdrop: BACKDROP,
          edits: vids.map((video, i) => ({ video, poster: i === 0 ? "/landing/edit-city.jpg" : "/landing/edit-gym.jpg" })), tags: [kept.current!, dropped.current!], reducedMotion: reduced,
        });
        setMode("3d");
      } catch {
        setMode("flat");
      }
    }).catch(() => setMode("flat"));
    return () => { dead = true; stop?.(); };
  }, []);

  return (
    <section className="lp-hero" aria-labelledby="lp-title">
      <div className="lp-stage" ref={host} data-mode={mode} aria-hidden="true">
        <canvas ref={canvas} />
        <span className="lp-tag kept" ref={kept}><Icon name="check" size={12} /> Kept · sharp and steady</span>
        <span className="lp-tag dropped" ref={dropped}>Dropped · shaky, too dark</span>
        {/* without WebGL (and while the scene loads): the photograph on its own */}
        <img className="lp-flat" src={BACKDROP.src} alt="" />
        {/* the finished edits; the scene plays them on the phone's screen */}
        <video ref={city} className="lp-hidden-video" src="/landing/edit-city.mp4" muted playsInline loop preload="auto" />
        <video ref={gym} className="lp-hidden-video" src="/landing/edit-gym.mp4" muted playsInline loop preload="auto" />
      </div>
      <div className="lp-hero-copy">
        <h1 id="lp-title">Raw footage in.<br /><span>Finished video out.</span></h1>
        <p>Drop in every clip you filmed. SEKT keeps the best moments, cuts them to the beat and hands you a video you'd actually post.</p>
        <div className="lp-actions">
          <Link className="lp-btn primary" to="/signup">Start free</Link>
          <a className="lp-btn" href="#try">Try a prompt</a>
        </div>
        <p className="lp-note">5 free AI edits. No card needed.</p>
      </div>
    </section>
  );
}
