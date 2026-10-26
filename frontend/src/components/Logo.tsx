// SEKT mark: a play triangle cut by a diagonal "edit" slice, plus the wordmark.
export default function Logo({ size = 28, word = true }: { size?: number; word?: boolean }) {
  return (
    <span className="logo" style={{ display: "inline-flex", alignItems: "center", gap: size * 0.32 }}>
      <svg width={size} height={size} viewBox="0 0 64 64" aria-hidden="true">
        <defs>
          <linearGradient id="sekt-g" x1="0" y1="0" x2="1" y2="1">
            <stop offset="0" stopColor="#8B5CF6" />
            <stop offset="0.55" stopColor="#6366F1" />
            <stop offset="1" stopColor="#22D3EE" />
          </linearGradient>
        </defs>
        <rect width="64" height="64" rx="18" fill="url(#sekt-g)" />
        <path d="M24 17.5 48 32 24 46.5Z" fill="#fff" />
        <path d="M14 50 50 14" stroke="#0b0b14" strokeWidth="5" strokeLinecap="round" opacity=".9" />
      </svg>
      {word && <span style={{ fontWeight: 800, fontSize: size * 0.62, letterSpacing: "0.14em" }}>SEKT</span>}
    </span>
  );
}
