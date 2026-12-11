import { useEffect, useRef, useState } from "react";
import { abs } from "../api";

/** The recipe from /versions/{n}/live (backend render/live.py), worked out at 1080 on the short side. */
export type LiveSeg = {
  id: string; asset_id: string; card: boolean; bg: string | null; start: number; end: number; speed: number; hold: number;
  volume: number; out_start: number; duration: number; play: number; in: { type: string; overlap: number };
  fx: number; fy: number; zoom: number; src_w: number; src_h: number;
};
export type LiveText = {
  id: string; kind: string; start: number; end: number; top: number; bottom: number; lines: string[]; fs: number;
  sub: string[]; sub_fs: number; shaped: boolean; shape_w: number; shape_h: number; style: string; size: string;
  color: string; accent: string; background: string | null; uppercase: boolean; y: number | null;
};
export type LiveEl = { id: string; kind: string; start: number; end: number; x: number; y: number; scale: number; box: [number, number, number, number]; movable: boolean };
export type LiveLayout = {
  width: number; height: number; total: number; segments: LiveSeg[];
  captions: { start: number; end: number; text: string; y: number; size: number }[];
  caption_style: { style: string; color: string; highlight: string; uppercase: boolean };
  texts: LiveText[]; elements: LiveEl[];
  music: { track: string; volume: number; fade_out: number; url: string } | null;
  color: { brightness: number; contrast: number; saturation: number; warmth: number; preset: string };
  letterbox: number; reframe: { aspect: string; mode: string; x: number | null; y: number | null };
  safe: [number, number]; skipped: string[]; proxies: Record<string, string | null>; stills: Record<string, string | null>;
};

/** Where a segment's crop sits in its source frame (the same maths as builder._frame, so the export matches). */
export function cropRect(s: LiveSeg, W: number, H: number, mode: string): [number, number, number, number] {
  const sw = s.src_w || W, sh = s.src_h || H, R = W / H, sa = sw / sh;
  let fx = s.fx, fy = s.fy;
  if (mode === "center") { fx = 0.5; fy = 0.5; }
  let cw = sa > R ? sh * R : sw, ch = sa > R ? sh : sw / R;
  const zoomed = s.zoom > 1.001;
  if (zoomed) { cw /= s.zoom; ch /= s.zoom; }
  if (!zoomed && Math.abs(sa - R) < 0.02) return [0, 0, sw, sh];
  const bias = mode === "center" ? 0.5 : 0.42;
  const x = zoomed || sa > R ? Math.max(0, Math.min(sw - cw, fx * sw - cw / 2)) : 0;
  const y = zoomed || sa <= R ? Math.max(0, Math.min(sh - ch, fy * sh - ch * bias)) : 0;
  return [x, y, cw, ch];
}

type Listener = { play?: () => void; pause?: () => void; ended?: () => void };

/** Plays a plan from the clips' proxies onto a canvas: cuts, crossfades, speed, freeze-frames, crop and reframe,
 *  colour, captions and texts, music through WebAudio. Looks like a <video> to the Player (currentTime, play …). */
export class LiveEngine {
  L: LiveLayout;
  canvas: HTMLCanvasElement | null = null;
  private pool = new Map<string, HTMLVideoElement>();
  private stills = new Map<string, HTMLImageElement>();
  private t = 0;
  private last = 0;
  private raf = 0;
  private running = false;
  private music: HTMLAudioElement | null = null;
  private ac: AudioContext | null = null;
  private gain: GainNode | null = null;
  private frames = 0;
  private fpsAt = 0;
  fps = 0;
  volume = 1;
  muted = false;
  loop = false;
  playbackRate = 1;
  on: Listener = {};

  constructor(L: LiveLayout) {
    this.L = L;
    this.raf = requestAnimationFrame(this.tick);
  }
  get duration() { return this.L.total; }
  get currentTime() { return this.t; }
  set currentTime(v: number) { this.t = Math.max(0, Math.min(v, this.L.total)); this.sync(true); }
  get paused() { return !this.running; }

  setLayout(L: LiveLayout) { this.L = L; this.music?.pause(); this.music = null; this.sync(true); }
  async play() {
    if (this.t >= this.L.total - 0.02) this.t = 0;
    this.running = true;
    this.last = performance.now();
    if (!this.ac && this.L.music) { // WebAudio needs a user gesture, which play() always is
      try {
        this.ac = new AudioContext();
        this.gain = this.ac.createGain();
        this.gain.connect(this.ac.destination);
      } catch { /* no WebAudio: music stays silent */ }
    }
    this.ac?.resume().catch(() => {});
    this.sync(true);
    this.on.play?.();
  }
  pause() {
    if (!this.running) return;
    this.running = false;
    this.pool.forEach((v) => v.pause());
    this.music?.pause();
    this.on.pause?.();
  }
  destroy() {
    cancelAnimationFrame(this.raf);
    this.pool.forEach((v) => { v.pause(); v.removeAttribute("src"); v.load(); });
    this.pool.clear();
    this.music?.pause();
    this.ac?.close().catch(() => {});
  }

  private el(seg: LiveSeg, i: number): HTMLVideoElement | null {
    const url = this.L.proxies[seg.asset_id];
    if (!url) return null;
    const key = `${seg.asset_id}:${i % 2}`; // two per clip, so a crossfade between two parts of one clip works
    let v = this.pool.get(key);
    if (!v) {
      v = document.createElement("video");
      v.src = abs(url);
      v.preload = "auto";
      v.playsInline = true;
      v.crossOrigin = "anonymous";
      this.pool.set(key, v);
    }
    return v;
  }
  private still(seg: LiveSeg): HTMLImageElement | null {
    const url = this.L.stills[seg.asset_id];
    if (!url) return null;
    let im = this.stills.get(seg.asset_id);
    if (!im) { im = new Image(); im.src = abs(url); this.stills.set(seg.asset_id, im); }
    return im;
  }

  /** Segments on screen at t, with their opacity (a crossfade overlaps the next clip into this one). */
  private active(t: number): { s: LiveSeg; i: number; a: number }[] {
    const out: { s: LiveSeg; i: number; a: number }[] = [];
    const segs = this.L.segments;
    segs.forEach((s, i) => {
      if (t < s.out_start - 1e-3 || t >= s.out_start + s.duration) return;
      const ov = s.in.overlap;
      out.push({ s, i, a: ov > 0 && i > 0 ? Math.min(1, (t - s.out_start) / ov) : 1 });
    });
    if (!out.length && segs.length) { const i = segs.length - 1; out.push({ s: segs[i], i, a: 1 }); }
    return out;
  }

  /** Keep the clip players on the clock: seek when they drift, pause what's off screen, pre-roll the next clip. */
  private sync(force = false) {
    const on = this.active(this.t);
    const used = new Set<HTMLVideoElement>();
    for (const { s, i, a } of on) {
      if (s.card) continue;
      const v = this.el(s, i);
      if (!v) continue;
      used.add(v);
      const into = this.t - s.out_start;
      const frozen = into > s.play;
      const target = s.start + Math.min(into, s.play) * s.speed;
      v.volume = Math.max(0, Math.min(1, s.volume * this.volume * a));
      v.muted = this.muted || s.volume === 0 || frozen;
      if (this.running && !frozen) {
        if (Math.abs(v.playbackRate - s.speed) > 1e-3) v.playbackRate = Math.max(0.25, Math.min(4, s.speed));
        if (force || Math.abs(v.currentTime - target) > 0.3) v.currentTime = target;
        if (v.paused) v.play().catch(() => {});
      } else {
        if (!v.paused) v.pause();
        if (force || Math.abs(v.currentTime - target) > 0.04) v.currentTime = target;
      }
    }
    const nextI = this.L.segments.findIndex((s) => s.out_start > this.t && s.out_start - this.t < 1.2);
    if (nextI >= 0 && !this.L.segments[nextI].card) { // pre-roll so the cut lands on a ready frame
      const v = this.el(this.L.segments[nextI], nextI);
      if (v && !used.has(v)) {
        used.add(v);
        if (!v.paused) v.pause();
        const want = this.L.segments[nextI].start;
        if (Math.abs(v.currentTime - want) > 0.05) v.currentTime = want;
      }
    }
    this.pool.forEach((v) => { if (!used.has(v) && !v.paused) v.pause(); });
    this.syncMusic(force);
  }

  private syncMusic(force: boolean) {
    const m = this.L.music;
    if (!m) return;
    if (!this.music) {
      this.music = new Audio(abs(m.url));
      this.music.crossOrigin = "anonymous";
      this.music.preload = "auto";
      if (this.ac && this.gain) {
        try { this.ac.createMediaElementSource(this.music).connect(this.gain); } catch { /* already wired */ }
      }
    }
    const a = this.music;
    const left = this.L.total - this.t;
    const fade = m.fade_out > 0 ? Math.max(0, Math.min(1, left / m.fade_out)) : 1;
    const vol = this.muted ? 0 : Math.min(1.5, m.volume * this.volume * fade);
    if (this.gain) { this.gain.gain.value = vol; a.volume = 1; } else a.volume = Math.min(1, vol);
    const dur = a.duration || 0;
    const want = dur ? this.t % dur : this.t;
    if (this.running) {
      if (force || Math.abs(a.currentTime - want) > 0.3) a.currentTime = want;
      if (a.paused) a.play().catch(() => {});
    } else if (!a.paused) a.pause();
  }

  private tick = (now: number) => {
    this.raf = requestAnimationFrame(this.tick);
    if (this.running) {
      this.t += ((now - this.last) / 1000) * this.playbackRate;
      if (this.t >= this.L.total) {
        if (this.loop) { this.t = 0; this.sync(true); } else { this.t = this.L.total; this.pause(); this.on.ended?.(); }
      }
      this.sync();
    }
    this.last = now;
    this.draw();
    this.frames++;
    if (now - this.fpsAt > 1000) { this.fps = Math.round((this.frames * 1000) / (now - this.fpsAt)); this.frames = 0; this.fpsAt = now; }
  };

  draw() {
    const c = this.canvas;
    const ctx = c?.getContext("2d");
    if (!c || !ctx) return;
    const { width: W, height: H } = this.L;
    const k = c.width / W;
    ctx.setTransform(k, 0, 0, k, 0, 0);
    ctx.filter = "none";
    ctx.globalAlpha = 1;
    ctx.fillStyle = "#000";
    ctx.fillRect(0, 0, W, H);
    const col = this.L.color;
    const filter = `brightness(${1 + col.brightness}) contrast(${col.contrast}) saturate(${col.saturation})`;
    for (const { s, i, a } of this.active(this.t)) {
      ctx.globalAlpha = a;
      if (s.card) {
        const [c1, c2] = (s.bg || "#121214").split(",");
        if (c2) { const g = ctx.createLinearGradient(0, 0, W, H); g.addColorStop(0, c1); g.addColorStop(1, c2); ctx.fillStyle = g; } else ctx.fillStyle = c1;
        ctx.fillRect(0, 0, W, H);
        continue;
      }
      const v = this.L.proxies[s.asset_id] ? this.el(s, i) : null;
      const src: CanvasImageSource | null = v && v.readyState >= 2 ? v : this.still(s);
      if (!src || (src instanceof HTMLImageElement && !src.complete)) continue;
      const sw = v ? v.videoWidth : (src as HTMLImageElement).naturalWidth, sh = v ? v.videoHeight : (src as HTMLImageElement).naturalHeight;
      const seg = { ...s, src_w: sw || s.src_w, src_h: sh || s.src_h };
      ctx.filter = filter;
      if (this.L.reframe.mode === "fit" && Math.abs(sw / sh - W / H) > 0.02) {
        ctx.filter = `${filter} blur(24px) brightness(0.94)`;
        cover(ctx, src, sw, sh, W, H);
        ctx.filter = filter;
        const r = Math.min(W / sw, H / sh);
        ctx.drawImage(src, (W - sw * r) / 2, (H - sh * r) / 2, sw * r, sh * r);
      } else {
        const [x, y, w, h] = cropRect(seg, W, H, this.L.reframe.mode);
        ctx.drawImage(src, x, y, w, h, 0, 0, W, H);
      }
    }
    ctx.filter = "none";
    ctx.globalAlpha = 1;
    if (col.warmth) { // a light warm/cool wash; the export grades properly
      ctx.fillStyle = col.warmth > 0 ? `rgba(255,150,40,${col.warmth * 0.12})` : `rgba(40,120,255,${-col.warmth * 0.12})`;
      ctx.fillRect(0, 0, W, H);
    }
    if (this.L.letterbox) { const b = H * this.L.letterbox; ctx.fillStyle = "#000"; ctx.fillRect(0, 0, W, b); ctx.fillRect(0, H - b, W, b); }
    this.drawTexts(ctx, W, H);
    this.drawCaptions(ctx, W);
  }

  private drawTexts(ctx: CanvasRenderingContext2D, W: number, H: number) {
    const vertical = H > W;
    for (const t of this.L.texts) {
      if (this.t < t.start || this.t >= t.end) continue;
      const lines = t.lines.map((l) => (t.uppercase ? l.toUpperCase() : l).replace(/:[a-z_]+:/g, "").trim());
      const left = t.kind === "lower_third";
      const x = left ? W * (vertical ? 0.08 : 0.06) : W / 2;
      let y = t.top;
      if (t.shaped) {
        ctx.fillStyle = t.background || (t.style === "button" ? t.accent : "#FFFFFF");
        const sx = left ? x : x - t.shape_w / 2;
        roundRect(ctx, sx, t.top, t.shape_w, t.shape_h, Math.min(t.fs * 0.35, t.shape_h / 2));
        ctx.fill();
        y += t.fs * 0.55;
      }
      ctx.textAlign = left ? "left" : "center";
      ctx.textBaseline = "top";
      ctx.font = `800 ${t.fs}px Inter, system-ui, sans-serif`;
      ctx.fillStyle = t.shaped && !t.background ? "#111" : t.color;
      ctx.lineJoin = "round";
      for (const ln of lines) {
        const px = left && t.shaped ? x + t.fs * 0.65 : x;
        if (!t.shaped) { ctx.strokeStyle = "rgba(0,0,0,.55)"; ctx.lineWidth = t.fs * 0.08; ctx.strokeText(ln, px, y); }
        ctx.fillText(ln, px, y);
        y += t.fs * 1.12;
      }
      ctx.font = `600 ${t.sub_fs}px Inter, system-ui, sans-serif`;
      for (const ln of t.sub) { ctx.fillText(ln, x, y + t.fs * 0.1); y += t.sub_fs * 1.25; }
    }
  }

  private drawCaptions(ctx: CanvasRenderingContext2D, W: number) {
    const cap = this.L.captions.find((c) => this.t >= c.start && this.t < c.end);
    if (!cap) return;
    const cs = this.L.caption_style;
    const text = cs.uppercase ? cap.text.toUpperCase() : cap.text;
    ctx.font = `800 ${cap.size}px Inter, system-ui, sans-serif`;
    ctx.textAlign = "center";
    ctx.textBaseline = "middle";
    if (cs.style === "boxed") {
      const w = ctx.measureText(text).width + cap.size * 0.6;
      ctx.fillStyle = "rgba(16,16,16,.8)";
      roundRect(ctx, W / 2 - w / 2, cap.y - cap.size * 0.7, w, cap.size * 1.4, cap.size * 0.2);
      ctx.fill();
    } else {
      ctx.lineJoin = "round";
      ctx.strokeStyle = "#000";
      ctx.lineWidth = cap.size * 0.12;
      ctx.strokeText(text, W / 2, cap.y);
    }
    ctx.fillStyle = cs.style === "karaoke" ? cs.highlight : cs.color;
    ctx.fillText(text, W / 2, cap.y);
  }
}

function cover(ctx: CanvasRenderingContext2D, src: CanvasImageSource, sw: number, sh: number, W: number, H: number) {
  const r = Math.max(W / sw, H / sh);
  ctx.drawImage(src, (W - sw * r) / 2, (H - sh * r) / 2, sw * r, sh * r);
}

function roundRect(ctx: CanvasRenderingContext2D, x: number, y: number, w: number, h: number, r: number) {
  ctx.beginPath();
  ctx.moveTo(x + r, y);
  ctx.arcTo(x + w, y, x + w, y + h, r);
  ctx.arcTo(x + w, y + h, x, y + h, r);
  ctx.arcTo(x, y + h, x, y, r);
  ctx.arcTo(x, y, x + w, y, r);
  ctx.closePath();
}

/** The canvas the engine draws on, sized to the frame (device pixels, capped at 2x). */
export function LiveCanvas({ engine, width, height, onClick }: { engine: LiveEngine; width: number; height: number; onClick?: () => void }) {
  const ref = useRef<HTMLCanvasElement>(null);
  useEffect(() => {
    const c = ref.current;
    if (!c) return;
    const dpr = Math.min(2, window.devicePixelRatio || 1);
    c.width = Math.max(1, Math.round(width * dpr));
    c.height = Math.max(1, Math.round(height * dpr));
    engine.canvas = c;
    engine.draw();
    return () => { if (engine.canvas === c) engine.canvas = null; };
  }, [engine, width, height]);
  return <canvas ref={ref} className="live-canvas" style={{ width, height }} onClick={onClick} />;
}

export function useFps(engine: LiveEngine | null) {
  const [fps, setFps] = useState(0);
  useEffect(() => {
    if (!engine) return;
    const id = window.setInterval(() => setFps(engine.fps), 1000);
    return () => window.clearInterval(id);
  }, [engine]);
  return fps;
}

const SIZES = ["s", "m", "l", "xl"] as const;
type Drag = { id: string; kind: "text" | "el"; mode: "move" | "size"; x0: number; y0: number; dx: number; dy: number; k: number };

/** Handles on the viewer: drag titles up and down, drag and resize graphics, snapping to the safe area and the
 *  centre line. Each gesture is one ordinary op through onEdit, so it lands as a version and undo works. */
export function Handles({ L, time, fw, fh, onEdit }: {
  L: LiveLayout; time: number; fw: number; fh: number; onEdit: (ops: object[], label: string) => void;
}) {
  const [drag, setDrag] = useState<Drag | null>(null);
  const s = fw / L.width; // layout px -> screen px
  const [safeTop, safeBot] = L.safe;
  const texts = L.texts.filter((t) => time >= t.start && time < t.end);
  const els = L.elements.filter((e) => e.movable && time >= e.start && time < e.end);
  if (!texts.length && !els.length) return null;

  const start = (e: React.PointerEvent, id: string, kind: Drag["kind"], mode: Drag["mode"]) => {
    e.preventDefault();
    e.stopPropagation();
    (e.currentTarget as HTMLElement).setPointerCapture(e.pointerId);
    setDrag({ id, kind, mode, x0: e.clientX, y0: e.clientY, dx: 0, dy: 0, k: 1 });
  };
  const move = (e: React.PointerEvent) => {
    if (!drag) return;
    const dx = e.clientX - drag.x0, dy = e.clientY - drag.y0;
    setDrag({ ...drag, dx, dy, k: Math.max(0.3, 1 + (dx + dy) / 160) });
  };
  const end = () => {
    if (!drag) return;
    const d = drag;
    setDrag(null);
    if (Math.abs(d.dx) + Math.abs(d.dy) < 3) return; // a click, not a drag
    if (d.kind === "text") {
      const t = L.texts.find((x) => x.id === d.id)!;
      if (d.mode === "move") {
        const y = snapY(t, d.dy);
        onEdit([{ op: "update_text", id: t.id, y: round(y) }], "Moved a text");
      } else {
        const i = SIZES.indexOf(t.size as any);
        const j = Math.max(0, Math.min(3, i + Math.round((d.k - 1) * 2.5)));
        if (j !== i) onEdit([{ op: "update_text", id: t.id, size: SIZES[j] }], `Made a text ${j > i ? "bigger" : "smaller"}`);
      }
    } else {
      const el = L.elements.find((x) => x.id === d.id)!;
      if (d.mode === "move") {
        const [x, y] = snapXY(el, d.dx, d.dy);
        onEdit([{ op: "update_element", id: el.id, x: round(x), y: round(y) }], `Moved the ${el.kind.replace(/_/g, " ")}`);
      } else {
        onEdit([{ op: "update_element", id: el.id, scale: round(Math.max(0.2, Math.min(3, el.scale * d.k))) }], `Resized the ${el.kind.replace(/_/g, " ")}`);
      }
    }
  };
  // a text's centre, as a share of the height, kept inside the safe area (and snapped to the middle)
  const snapY = (t: LiveText, dy: number) => {
    const h = (t.bottom - t.top) / L.height;
    let y = ((t.top + t.bottom) / 2 + dy / s) / L.height;
    y = Math.max(safeTop + h / 2, Math.min(safeBot - h / 2, y));
    if (Math.abs(y - 0.5) < 0.02) y = 0.5;
    return Math.max(0.03, Math.min(0.97, y));
  };
  const snapXY = (el: LiveEl, dx: number, dy: number) => {
    const [, , w, h] = el.box;
    let x = el.x + dx / s / L.width, y = el.y + dy / s / L.height;
    const hw = w / 2 / L.width, hh = h / 2 / L.height;
    x = Math.max(0.04 + hw, Math.min(0.96 - hw, x));
    y = Math.max(safeTop + hh, Math.min(safeBot - hh, y));
    if (Math.abs(x - 0.5) < 0.02) x = 0.5;
    return [x, y];
  };
  const textBox = (t: LiveText) => {
    const w = t.shaped ? t.shape_w : Math.max(...t.lines.map((l) => l.length), 4) * t.fs * 0.56;
    const left = t.kind === "lower_third" ? L.width * (L.height > L.width ? 0.08 : 0.06) : L.width / 2 - w / 2;
    return [left, t.top, Math.min(w, L.width), t.bottom - t.top];
  };

  return (
    <div className="handles" onPointerMove={move} onPointerUp={end} onPointerCancel={() => setDrag(null)}>
      {drag && <>
        <i className="safe-line" style={{ top: safeTop * fh }} /><i className="safe-line" style={{ top: safeBot * fh }} />
        <i className="center-line" style={{ left: fw / 2 }} />
      </>}
      {texts.map((t) => {
        const [x, y, w, h] = textBox(t);
        const on = drag?.id === t.id;
        const ty = on && drag.mode === "move" ? (snapY(t, drag.dy) * L.height - (t.bottom - t.top) / 2 - t.top) * s : 0;
        const k = on && drag.mode === "size" ? drag.k : 1;
        return (
          <div key={t.id} className={`handle-box ${on ? "on" : ""}`} title="Drag to move up or down; drag the corner to resize"
            style={{ left: x * s, top: y * s + ty, width: w * s, height: h * s, transform: `scale(${k})` }}
            onPointerDown={(e) => start(e, t.id, "text", "move")}>
            <span className="handle-corner" onPointerDown={(e) => start(e, t.id, "text", "size")} />
          </div>
        );
      })}
      {els.map((el) => {
        const [x, y, w, h] = el.box;
        const on = drag?.id === el.id;
        let ox = 0, oy = 0;
        if (on && drag.mode === "move") { const [nx, ny] = snapXY(el, drag.dx, drag.dy); ox = (nx - el.x) * L.width * s; oy = (ny - el.y) * L.height * s; }
        const k = on && drag.mode === "size" ? drag.k : 1;
        return (
          <div key={el.id} className={`handle-box el ${on ? "on" : ""}`} title={`${el.kind.replace(/_/g, " ")}: drag to move; drag the corner to resize`}
            style={{ left: x * s + ox, top: y * s + oy, width: w * s, height: h * s, transform: `scale(${k})` }}
            onPointerDown={(e) => start(e, el.id, "el", "move")}>
            <span className="handle-tag">{el.kind.replace(/_/g, " ")}</span>
            <span className="handle-corner" onPointerDown={(e) => start(e, el.id, "el", "size")} />
          </div>
        );
      })}
    </div>
  );
}

const round = (n: number) => Math.round(n * 1000) / 1000;

/** Drag the crop window over the whole source frame of the clip under the playhead. Lands as one reframe op
 *  (mode "manual"); "Follow the subject" goes back to automatic framing. */
export function ReframeBox({ L, time, thumb, onEdit, onClose }: {
  L: LiveLayout; time: number; thumb: string | null; onEdit: (ops: object[], label: string) => void; onClose: () => void;
}) {
  const seg = L.segments.find((s) => time >= s.out_start && time < s.out_start + s.duration) ?? L.segments[0];
  const stage = useRef<HTMLDivElement>(null);
  const [size, setSize] = useState<[number, number]>([0, 0]);
  const [pos, setPos] = useState<[number, number] | null>(null);
  const drag = useRef<{ x0: number; y0: number; p0: [number, number] } | null>(null);
  useEffect(() => {
    const el = stage.current;
    if (!el) return;
    const ro = new ResizeObserver(([e]) => setSize([e.contentRect.width, e.contentRect.height]));
    ro.observe(el);
    return () => ro.disconnect();
  }, []);
  if (!seg || seg.card || !seg.src_w) return null;
  const sw = seg.src_w, sh = seg.src_h;
  const mode = L.reframe.mode === "fit" ? "subject" : L.reframe.mode;
  const [cx, cy, cw, ch] = cropRect(seg, L.width, L.height, mode);
  const fit = Math.min(size[0] / sw, size[1] / sh) || 0;
  const iw = sw * fit, ih = sh * fit;
  const [px, py] = pos ?? [cx, cy];
  const down = (e: React.PointerEvent) => {
    (e.currentTarget as HTMLElement).setPointerCapture(e.pointerId);
    drag.current = { x0: e.clientX, y0: e.clientY, p0: [px, py] };
  };
  const moveTo = (e: React.PointerEvent) => {
    const d = drag.current;
    if (!d || !fit) return;
    setPos([Math.max(0, Math.min(sw - cw, d.p0[0] + (e.clientX - d.x0) / fit)), Math.max(0, Math.min(sh - ch, d.p0[1] + (e.clientY - d.y0) / fit))]);
  };
  const apply = () => {
    const [x, y] = pos ?? [cx, cy];
    const fx = (x + cw / 2) / sw, fy = (y + ch * 0.42) / sh; // the renderer keeps faces in the upper part (0.42)
    onEdit([{ op: "reframe", aspect: L.reframe.aspect, mode: "manual", x: round(Math.min(1, Math.max(0, fx))), y: round(Math.min(1, Math.max(0, fy))) }], "Moved the frame");
    onClose();
  };
  return (
    <div className="reframe-panel" role="dialog" aria-label="Move the frame">
      <div className="reframe-stage" ref={stage}>
        {fit > 0 && (
          <div className="reframe-src" style={{ width: iw, height: ih, backgroundImage: thumb ? `url(${abs(thumb)})` : undefined }}>
            <div className="reframe-win" style={{ left: px * fit, top: py * fit, width: cw * fit, height: ch * fit }}
              onPointerDown={down} onPointerMove={moveTo} onPointerUp={() => { drag.current = null; }} />
          </div>
        )}
      </div>
      <div className="row" style={{ gap: 6, marginTop: 8 }}>
        <span className="tiny faint grow">Drag the box to choose what stays in the {L.reframe.aspect} frame. It applies to every clip.</span>
        <button className="btn xs ghost" onClick={() => { onEdit([{ op: "reframe", aspect: L.reframe.aspect, mode: "subject" }], "Frame follows the subject"); onClose(); }}>Follow the subject</button>
        <button className="btn xs ghost" onClick={onClose}>Cancel</button>
        <button className="btn xs primary" onClick={apply} disabled={!pos}>Apply</button>
      </div>
    </div>
  );
}
