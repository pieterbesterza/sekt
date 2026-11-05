import { useEffect, useState } from "react";
import { api } from "../api";
import { Icon } from "../components/Icon";

export type Style = { id: string; name: string; blurb: string; best_for: string; aspect: string };

const ICONS: Record<string, string> = {
  ugc: "mic", talking: "mic", tutorial: "layers", vlog: "film", lifestyle: "sparkles", product: "eye",
  cinematic: "film", highlights: "play", property: "home",
};
const ASPECT_LABEL: Record<string, string> = { "9:16": "Vertical", "16:9": "Wide", "4:5": "Portrait", "1:1": "Square" };

export type Trend = { id: string; name: string; blurb: string };

let cache: Style[] | null = null;
let trendCache: Trend[] = [];
export function useStyles(): Style[] {
  const [styles, setStyles] = useState<Style[]>(cache ?? []);
  useEffect(() => {
    if (cache) return;
    api<{ styles: Style[]; trends: Trend[] }>("/api/styles").then((r) => { cache = r.styles; trendCache = r.trends ?? []; setStyles(r.styles); }).catch(() => {});
  }, []);
  return styles;
}

/** Looks measured from today's most-watched videos. They dress the current cut rather than starting over, and are free. */
export function TrendList({ onPick, disabled }: { onPick: (id: string) => void; disabled?: boolean }) {
  useStyles();
  if (!trendCache.length) return null;
  return (
    <div className="trend-list" aria-label="Trending looks">
      {trendCache.map((t) => (
        <button key={t.id} type="button" className="trend-row" disabled={disabled} onClick={() => onPick(t.id)}>
          <b>{t.name}</b><span>{t.blurb}</span>
        </button>
      ))}
    </div>
  );
}

/** Cards for choosing a style. `value` highlights the current one. */
export function StyleGrid({ value, onPick, disabled }: { value?: string | null; onPick: (id: string) => void; disabled?: boolean }) {
  const styles = useStyles();
  return (
    <div className="style-grid" role="listbox" aria-label="Video styles">
      {styles.map((s) => (
        <button key={s.id} type="button" role="option" aria-selected={value === s.id} disabled={disabled}
          className={`style-card ${value === s.id ? "on" : ""}`} onClick={() => onPick(s.id)} title={s.best_for}>
          <span className="style-ic"><Icon name={ICONS[s.id] ?? "sparkles"} size={16} /></span>
          <span className="style-text">
            <span className="style-name">{s.name}</span>
            <span className="style-blurb">{s.blurb}</span>
          </span>
          <span className="chip tiny style-aspect">{ASPECT_LABEL[s.aspect] ?? s.aspect}</span>
        </button>
      ))}
    </div>
  );
}

/** A compact, scrollable row of style chips for the chat footer. */
export function StyleChips({ value, onPick, disabled }: { value?: string | null; onPick: (id: string) => void; disabled?: boolean }) {
  const styles = useStyles();
  if (!styles.length) return null;
  return (
    <div className="style-chips" aria-label="Start from a style">
      <span className="tiny faint">Style:</span>
      {styles.map((s) => (
        <button key={s.id} type="button" className={`chip click ${value === s.id ? "violet" : ""}`} disabled={disabled} onClick={() => onPick(s.id)} title={s.blurb}>
          {s.name}
        </button>
      ))}
    </div>
  );
}
