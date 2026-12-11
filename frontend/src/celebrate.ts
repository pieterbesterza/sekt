/** A short confetti burst on a full-screen canvas that removes itself. Skipped for people who ask for less motion. */
export function celebrate(palette?: string[]): void {
  if (typeof window === "undefined" || window.matchMedia?.("(prefers-reduced-motion: reduce)").matches) return;
  const canvas = document.createElement("canvas");
  canvas.setAttribute("aria-hidden", "true");
  canvas.style.cssText = "position:fixed;inset:0;width:100vw;height:100vh;pointer-events:none;z-index:9999";
  document.body.appendChild(canvas);
  const ctx = canvas.getContext("2d");
  if (!ctx) { canvas.remove(); return; }
  const dpr = Math.min(window.devicePixelRatio || 1, 2);
  const W = window.innerWidth, H = window.innerHeight;
  canvas.width = W * dpr; canvas.height = H * dpr;
  ctx.scale(dpr, dpr);
  const css = getComputedStyle(document.documentElement);
  const tok = (n: string, f: string) => css.getPropertyValue(n).trim() || f;
  const colors = palette ?? [tok("--accent", "#88c5ec"), tok("--green", "#48c784"), tok("--amber", "#f0b54a"), tok("--text-track", "#c9a7ef"), "#ffffff"];
  const count = Math.round(Math.min(220, Math.max(90, W / 6)));
  // two bursts from the lower corners, angled up and inwards
  const parts = Array.from({ length: count }, (_, i) => {
    const left = i % 2 === 0;
    const angle = (left ? -60 : -120) * (Math.PI / 180) + (Math.random() - 0.5) * 0.9;
    const speed = (H / 55) * (0.65 + Math.random() * 0.7);
    return {
      x: left ? W * 0.08 : W * 0.92, y: H * 0.95,
      vx: Math.cos(angle) * speed, vy: Math.sin(angle) * speed,
      w: 6 + Math.random() * 6, h: 3 + Math.random() * 5, r: Math.random() * Math.PI, vr: (Math.random() - 0.5) * 0.35,
      c: colors[i % colors.length], wob: Math.random() * 10,
    };
  });
  const start = performance.now();
  const DURATION = 3200;
  const frame = (t: number) => {
    const age = t - start;
    ctx.clearRect(0, 0, W, H);
    for (const p of parts) {
      p.vy += 0.32; p.vx *= 0.985; p.vy *= 0.985;
      p.x += p.vx + Math.sin((age / 180) + p.wob) * 0.6; p.y += p.vy; p.r += p.vr;
      ctx.save();
      ctx.globalAlpha = Math.max(0, 1 - Math.max(0, age - DURATION + 900) / 900);
      ctx.translate(p.x, p.y); ctx.rotate(p.r);
      ctx.fillStyle = p.c;
      ctx.fillRect(-p.w / 2, -p.h / 2, p.w, p.h * Math.abs(Math.cos(p.r * 2)) + 1);
      ctx.restore();
    }
    if (age < DURATION) requestAnimationFrame(frame);
    else canvas.remove();
  };
  requestAnimationFrame(frame);
}
