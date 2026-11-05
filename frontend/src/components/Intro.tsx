// The app's opening: "the first cut". A timeline bar draws in, a light-blue playhead scrubs along it, and each
// letter of SEKT cuts in as the playhead passes (a white flash that settles into the logo's blue). The playhead
// then retracts and parks as the square at the end of the bar, which is exactly the logo, and the app takes over.
// All vector (the letters are the font's own outlines, see logoPaths.ts), so it's sharp on any screen.
import { useEffect, useState } from "react";
import { LETTERS, WORDMARK } from "./logoPaths";

// geometry in font units, matching the Logo component (letters 0.82 × size, bar 2.6 × size below a 0.12 × size gap)
const SIZE = 1000 / 0.82;
const BAR_Y = WORDMARK.cap + SIZE * 0.12 + 40;
const BAR_H = SIZE * 0.1;
const BAR_W = SIZE * 2.6;
const HEAD_X = BAR_W * 0.91; // where the playhead parks: the logo's square
const HEAD_W = BAR_W * 0.09;
const SCRUB_MS = 760; // the playhead's run from the left edge to its parking spot
const START_MS = 260; // after the bar starts drawing
const DONE_MS = 1650; // when the app fades in

const reduced = () => {
  try {
    return window.matchMedia("(prefers-reduced-motion: reduce)").matches;
  } catch {
    return false;
  }
};

export default function Intro({ onDone }: { onDone: () => void }) {
  const [leaving, setLeaving] = useState(false);
  useEffect(() => {
    const still = reduced();
    const a = window.setTimeout(() => setLeaving(true), still ? 700 : DONE_MS);
    const b = window.setTimeout(onDone, (still ? 700 : DONE_MS) + 340);
    return () => { window.clearTimeout(a); window.clearTimeout(b); };
  }, [onDone]);
  const pad = 140;
  return (
    <div className={`intro ${leaving ? "leaving" : ""}`} aria-hidden="true">
      <svg className="intro-mark" viewBox={`${-pad} ${-pad} ${BAR_W + pad * 2} ${BAR_Y + BAR_H + pad * 2}`}
        style={{ ["--scrub" as any]: `${SCRUB_MS}ms`, ["--start" as any]: `${START_MS}ms`,
          ["--line" as any]: `${SCRUB_MS + 420}ms`, ["--park" as any]: `${START_MS + SCRUB_MS}ms`,
          ["--head-x" as any]: `${HEAD_X}px` }}>
        <defs>
          <linearGradient id="intro-bar" x1="0" x2="1">
            <stop offset="0" stopColor="#88C5EC" stopOpacity="0" />
            <stop offset="1" stopColor="#88C5EC" />
          </linearGradient>
        </defs>
        {/* the track: draws out behind the playhead */}
        <rect className="intro-track" x={0} y={BAR_Y} width={HEAD_X - BAR_W * 0.03} height={BAR_H} fill="url(#intro-bar)" />
        {LETTERS.map((l, i) => {
          // a letter cuts in when the playhead reaches its middle
          const at = START_MS + SCRUB_MS * Math.min(1, (l.x + l.adv / 2) / HEAD_X);
          return (
            <g key={l.ch + i} transform={`translate(${l.x} 0)`}>
              <path className="intro-letter" d={l.d} style={{ animationDelay: `${Math.round(at)}ms` }} />
            </g>
          );
        })}
        {/* the playhead: a line through the letters on a square that rides the bar, then parks as the logo's square */}
        <g className="intro-head">
          <rect className="intro-head-line" x={HEAD_W / 2 - 9} y={-60} width={18} height={BAR_Y + 60} rx={9} />
          <rect className="intro-head-square" x={0} y={BAR_Y} width={HEAD_W} height={BAR_H} fill="#88C5EC" />
        </g>
      </svg>
    </div>
  );
}
