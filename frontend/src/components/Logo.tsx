// SEKT wordmark: light-blue letters over a bar that fades in from the left and ends in a small square
// (the "playhead" of a timeline). `word={false}` gives the compact square mark used where space is tight.
export default function Logo({ size = 28, word = true }: { size?: number; word?: boolean }) {
  if (!word) return <img src="/sekt-icon-192.png" alt="SEKT" width={size} height={size} style={{ display: "block" }} />;
  return (
    <span className="logo" aria-label="SEKT" style={{ display: "inline-flex", flexDirection: "column", gap: size * 0.12, lineHeight: 1 }}>
      <span style={{ fontWeight: 650, fontSize: size * 0.82, letterSpacing: "0.06em", color: "#88C5EC" }}>SEKT</span>
      <svg width={size * 2.6} height={Math.max(3, size * 0.1)} viewBox="0 0 100 4" preserveAspectRatio="none" aria-hidden="true">
        <defs>
          <linearGradient id="sekt-bar" x1="0" x2="1">
            <stop offset="0" stopColor="#88C5EC" stopOpacity="0" />
            <stop offset="1" stopColor="#88C5EC" />
          </linearGradient>
        </defs>
        <rect width="88" height="4" fill="url(#sekt-bar)" />
        <rect x="91" width="9" height="4" fill="#88C5EC" />
      </svg>
    </span>
  );
}
