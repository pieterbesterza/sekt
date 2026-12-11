// The holiday layer of the signed-in app: slow snow behind the panels, a string of lights along the top of the page
// and a hat on the logo. Never in the editor (footage must read true) and never on the public pages.
import { useEffect, useRef } from "react";

/** Sparse, slow snowfall on a fixed canvas behind the content. Stops when the tab is hidden; none with reduced motion. */
export function Snow() {
  const ref = useRef<HTMLCanvasElement>(null);
  useEffect(() => {
    const canvas = ref.current;
    if (!canvas || window.matchMedia?.("(prefers-reduced-motion: reduce)").matches) return;
    const ctx = canvas.getContext("2d");
    if (!ctx) return;
    let W = 0, H = 0, raf = 0, last = performance.now();
    const dpr = Math.min(window.devicePixelRatio || 1, 2);
    const size = () => {
      W = window.innerWidth; H = window.innerHeight;
      canvas.width = W * dpr; canvas.height = H * dpr;
      ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    };
    size();
    const n = Math.round(Math.min(90, Math.max(30, (W * H) / 22000)));
    const flakes = Array.from({ length: n }, () => {
      const z = Math.random(); // depth: far flakes are smaller, slower and fainter
      return { x: Math.random() * W, y: Math.random() * H, r: 0.8 + z * 2.2, v: 10 + z * 28, a: 0.18 + z * 0.4, p: Math.random() * 6.28 };
    });
    const frame = (t: number) => {
      const dt = Math.min(0.05, (t - last) / 1000);
      last = t;
      ctx.clearRect(0, 0, W, H);
      for (const f of flakes) {
        f.y += f.v * dt;
        f.x += Math.sin(t / 2400 + f.p) * 8 * dt;
        if (f.y > H + 4) { f.y = -4; f.x = Math.random() * W; }
        ctx.globalAlpha = f.a;
        ctx.beginPath();
        ctx.arc(f.x, f.y, f.r, 0, 6.2832);
        ctx.fillStyle = "#e9f3fb";
        ctx.fill();
      }
      raf = requestAnimationFrame(frame);
    };
    const vis = () => {
      cancelAnimationFrame(raf);
      if (!document.hidden) { last = performance.now(); raf = requestAnimationFrame(frame); }
    };
    vis();
    window.addEventListener("resize", size);
    document.addEventListener("visibilitychange", vis);
    return () => { cancelAnimationFrame(raf); window.removeEventListener("resize", size); document.removeEventListener("visibilitychange", vis); };
  }, []);
  return <canvas ref={ref} className="snow" aria-hidden="true" />;
}

const BULBS = ["var(--xmas-red)", "var(--xmas-gold)", "var(--xmas-pine)", "var(--accent)"];

/** A slack wire with bulbs that twinkle out of step. Drawn as one SVG that repeats across the width. */
export function Lights() {
  const bulbs = Array.from({ length: 8 }, (_, i) => {
    const x = 15 + i * 30;
    const y = 6 + Math.sin(((i + 0.5) / 8) * Math.PI) * 7; // sits on the sagging wire
    return { x, y, c: BULBS[i % 4], d: (i * 0.73) % 2.6 };
  });
  return (
    <div className="xmas-lights" aria-hidden="true">
      <svg width="100%" height="26" preserveAspectRatio="none">
        <defs>
          <pattern id="xmas-lights" width="240" height="26" patternUnits="userSpaceOnUse">
            <path d="M0 4 Q120 22 240 4" fill="none" stroke="#3a3a40" strokeWidth="1.2" />
            {bulbs.map((b, i) => (
              <g key={i} transform={`translate(${b.x} ${b.y})`}>
                <rect x="-1.6" y="-1" width="3.2" height="3" rx="0.6" fill="#55555c" />
                <ellipse className="bulb" cx="0" cy="6" rx="3" ry="4.4" fill={b.c} style={{ animationDelay: `${b.d}s` }} />
              </g>
            ))}
          </pattern>
        </defs>
        <rect width="100%" height="26" fill="url(#xmas-lights)" />
      </svg>
    </div>
  );
}

/** A small hat that sits on the S of the logo. */
export function Hat({ size = 22 }: { size?: number }) {
  return (
    <svg className="xmas-hat" width={size} height={size * 0.82} viewBox="0 0 28 23" aria-hidden="true">
      <path d="M4 17C6 9 11 3.5 18 3c3.4-.2 5.6 2 6.6 5.4L21 9c-1.6-1.6-3.4-1.8-4.6-.6-1.8 1.8-2.6 5-2.8 8.6z" fill="var(--xmas-red)" />
      <path d="M2.4 16.2c4.4-1.6 9.6-1.9 14.6-.6l-.5 4.3c-4.6-1.2-9.2-1-13.6.5z" fill="#f2f2f3" />
      <circle cx="24.4" cy="9.6" r="2.7" fill="#f2f2f3" />
    </svg>
  );
}
