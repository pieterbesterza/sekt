import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { Link } from "react-router-dom";
import { api } from "../api";
import { useApp } from "../App";
import { Icon } from "../components/Icon";
import { inviteLink } from "../referral";
import { useTitle } from "../title";
import { PayoutModal, type Data } from "./Referrals";

/* Referral HQ: the numbers behind your invite link, charted. Every value comes from GET /api/referrals and
   GET /api/referrals/insights; nothing here is estimated except the pace line, which says so. */

type Day = { d: string; visits: number; joins: number; subs: number; usd: number };
type Insights = {
  code: string; today: string; visits_since: string | null; days: Day[];
  totals: { visits: number; joins: number; subs: number; earned_usd: number; voided: number };
  by_status: Record<string, number>; plans: Record<string, number>; avg_days_to_pay: number | null;
  month_count: number; monthly_cap: number; cash_reward_usd: number; unlocks: { at: string; usd: number }[];
};
type Range = 7 | 30 | 90 | 0;

const usd = (n: number) => `$${n.toFixed(n % 1 ? 2 : 0)}`;
const fmt = (n: number) => (n >= 10000 ? `${(n / 1000).toFixed(n >= 100000 ? 0 : 1)}K` : n.toLocaleString());
const pct = (a: number, b: number) => (b ? `${Math.round((a / b) * 100)}%` : "–");
const short = (iso: string) => new Date(`${iso.slice(0, 10)}T12:00:00`).toLocaleDateString(undefined, { day: "numeric", month: "short" });
const daysUntil = (iso: string) => Math.max(0, Math.ceil((new Date(iso).getTime() - Date.now()) / 864e5));

const STATUS: { id: string; label: string; color: string }[] = [
  { id: "joined", label: "Signed up", color: "#5c5c64" },
  { id: "pending", label: "Held", color: "var(--amber)" },
  { id: "available", label: "Earned", color: "var(--green)" },
  { id: "paid", label: "Paid out", color: "var(--accent)" },
  { id: "cancelled", label: "Refunded", color: "var(--red)" },
  { id: "not_counted", label: "Not counted", color: "#3a3a40" },
];
const STATUS_OF = Object.fromEntries(STATUS.map((s) => [s.id, s]));

const RANKS = [
  { at: 0, name: "Rookie" }, { at: 1, name: "Scout" }, { at: 5, name: "Promoter" },
  { at: 20, name: "Ambassador" }, { at: 50, name: "Legend" },
];

function useWidth<T extends HTMLElement>(): [React.RefObject<T>, number] {
  const ref = useRef<T>(null);
  const [w, setW] = useState(0);
  useEffect(() => {
    const el = ref.current;
    if (!el) return;
    const ro = new ResizeObserver(([e]) => setW(Math.round(e.contentRect.width)));
    ro.observe(el);
    return () => ro.disconnect();
  }, []);
  return [ref, w];
}

/** Clean y-axis ticks: 0 and up to 4 round steps covering max. */
function ticks(max: number): number[] {
  if (max <= 0) return [0, 1];
  const raw = max / 4;
  const mag = 10 ** Math.floor(Math.log10(raw));
  const step = [1, 2, 5, 10].map((m) => m * mag).find((s) => s >= raw) ?? raw;
  const top = Math.max(step, Math.ceil(max / step) * step);
  const out: number[] = [];
  for (let v = 0; v <= top + 1e-9; v += step) out.push(Math.round(v * 100) / 100);
  return out;
}

// ---------------------------------------------------------------------------------------------------------------

export default function ReferralHQ() {
  useTitle("Referral HQ");
  const { toast } = useApp();
  const [d, setD] = useState<Data | null>(null);
  const [ins, setIns] = useState<Insights | null>(null);
  const [range, setRange] = useState<Range>(30);
  const [asking, setAsking] = useState(false);
  const [loadedAt, setLoadedAt] = useState<Date | null>(null);
  const [busy, setBusy] = useState(false);
  const [failed, setFailed] = useState("");

  const load = useCallback(async () => {
    setBusy(true);
    try {
      const [a, b] = await Promise.all([api<Data>("/api/referrals"), api<Insights>("/api/referrals/insights")]);
      setD(a); setIns(b); setLoadedAt(new Date()); setFailed("");
    } catch (e) {
      setFailed((e as Error).message);
      toast((e as Error).message, "error");
    } finally {
      setBusy(false);
    }
  }, [toast]);
  useEffect(() => { load(); }, [load]);

  const days = useMemo(() => (ins ? (range ? ins.days.slice(-range) : ins.days) : []), [ins, range]);
  const prev = useMemo(() => (ins && range ? ins.days.slice(-range * 2, -range) : []), [ins, range]);
  const sum = (arr: Day[], k: keyof Omit<Day, "d">) => arr.reduce((s, x) => s + (x[k] as number), 0);

  const subsAll = ins?.totals.subs ?? 0;
  const rankIdx = RANKS.reduce((i, r, j) => (subsAll >= r.at ? j : i), 0);
  const rank = RANKS[rankIdx];
  const next = RANKS[rankIdx + 1];

  const last30 = ins ? sum(ins.days.slice(-30), "usd") : 0;

  return (
    <div className="rhq">
      <header className="rhq-head">
        <div className="grow col" style={{ gap: 4 }}>
          <div className="row" style={{ gap: 12, flexWrap: "wrap" }}>
            <h1>Referral HQ</h1>
            {ins && <span className="rhq-rank" title={next ? `${next.at - subsAll} more subscriber${next.at - subsAll === 1 ? "" : "s"} to ${next.name}` : "Top rank"}>
              <i aria-hidden /> {rank.name}
            </span>}
          </div>
          <div className="muted small row" style={{ gap: 8, flexWrap: "wrap" }}>
            <span className="rhq-live"><i aria-hidden />{loadedAt ? `Synced ${loadedAt.toLocaleTimeString(undefined, { hour: "2-digit", minute: "2-digit" })}` : "Syncing"}</span>
            <span>Every visit, sign-up and dollar from your invite link.</span>
          </div>
        </div>
        <div className="row rhq-head-acts">
          <button className="btn" onClick={load} disabled={busy} aria-label="Refresh numbers">{busy ? <span className="spinner" /> : <Icon name="loop" size={15} />} Refresh</button>
          <Link className="btn" to="/referrals"><Icon name="share" size={15} /> Refer and earn</Link>
        </div>
      </header>

      {failed && !ins ? (
        <section className="rhq-card pad col" style={{ gap: 10, alignItems: "flex-start" }}>
          <h2>Couldn't load your numbers</h2>
          <p className="small muted">{failed}</p>
          <button className="btn" onClick={load}>Try again</button>
        </section>
      ) : !ins || !d ? (
        <div className="rhq-loading"><span className="spinner" /> Loading your referral numbers</div>
      ) : (
        <>
          <div className="rhq-filter row">
            <div className="seg-toggle" role="radiogroup" aria-label="Time range">
              {([7, 30, 90, 0] as Range[]).map((r) => (
                <button key={r} role="radio" aria-checked={range === r} className={range === r ? "on" : ""} onClick={() => setRange(r)}>{r ? `${r} days` : "All time"}</button>
              ))}
            </div>
            <span className="grow" />
            <span className="tiny faint">{short(days[0].d)} – {short(days[days.length - 1].d)}</span>
          </div>

          <div className="rhq-kpis">
            <Kpi label="Link visits" value={sum(days, "visits")} before={range ? sum(prev, "visits") : null} series={days.map((x) => x.visits)} hint={ins.visits_since ? `Counted since ${short(ins.visits_since)}` : "Counting starts with your next visit"} />
            <Kpi label="Sign-ups" value={sum(days, "joins")} before={range ? sum(prev, "joins") : null} series={days.map((x) => x.joins)} hint={sum(days, "visits") ? `${pct(sum(days, "joins"), sum(days, "visits"))} of visits` : "Friends who made an account"} />
            <Kpi label="Subscribed" value={sum(days, "subs")} before={range ? sum(prev, "subs") : null} series={days.map((x) => x.subs)} hint={sum(days, "joins") ? `${pct(sum(days, "subs"), sum(days, "joins"))} of sign-ups` : "Friends on a paid plan"} />
            <Kpi label="Earned" value={sum(days, "usd")} money before={range ? sum(prev, "usd") : null} series={days.map((x) => x.usd)} hint={last30 ? `${usd(last30 * 12)} a year at your 30-day pace` : `${usd(ins.cash_reward_usd)} per subscriber`} />
          </div>

          <div className="rhq-grid">
            <section className="rhq-card pad rhq-span2" aria-labelledby="rhq-growth">
              <div className="rhq-card-head">
                <div><h2 id="rhq-growth">Growth</h2><p className="tiny faint">Running total of friends, all time</p></div>
                <Legend items={[["Signed up", "var(--rhq-a)"], ["Subscribed", "var(--rhq-b)"]]} />
              </div>
              <GrowthChart all={ins.days} shown={days} />
            </section>

            <section className="rhq-card pad" aria-labelledby="rhq-payout">
              <div className="rhq-card-head"><h2 id="rhq-payout">Next payout</h2></div>
              <PayoutGauge d={d} onRequest={() => setAsking(true)} />
            </section>

            <section className="rhq-card pad rhq-span2" aria-labelledby="rhq-daily">
              <div className="rhq-card-head">
                <div><h2 id="rhq-daily">Daily link visits</h2><p className="tiny faint">Hover a day for its sign-ups and subscribers</p></div>
              </div>
              <DailyChart days={days} />
            </section>

            <section className="rhq-card pad" aria-labelledby="rhq-funnel">
              <div className="rhq-card-head"><div><h2 id="rhq-funnel">Funnel</h2><p className="tiny faint">{range ? `Last ${range} days` : "All time"}</p></div></div>
              <Funnel steps={[["Visited", sum(days, "visits")], ["Signed up", sum(days, "joins")], ["Subscribed", sum(days, "subs")]]} />
              <dl className="rhq-facts">
                <div><dt>Avg. time to subscribe</dt><dd>{ins.avg_days_to_pay == null ? "–" : `${ins.avg_days_to_pay} days`}</dd></div>
                <div><dt>Lifetime earned</dt><dd>{usd(ins.totals.earned_usd)}</dd></div>
              </dl>
            </section>

            <section className="rhq-card pad rhq-ring-wrap" aria-labelledby="rhq-mix">
              <div className="rhq-card-head"><div><h2 id="rhq-mix">Friends by status</h2><p className="tiny faint">All {ins.totals.joins} friend{ins.totals.joins === 1 ? "" : "s"}</p></div></div>
              <StatusRing counts={ins.by_status} total={ins.totals.joins} />
            </section>

            <section className="rhq-card pad" aria-labelledby="rhq-month">
              <div className="rhq-card-head"><div><h2 id="rhq-month">This month</h2><p className="tiny faint">Subscribers that count, of the {ins.monthly_cap} a month limit</p></div></div>
              <div className="rhq-cap">
                <div className="rhq-big">{ins.month_count}<span className="faint"> / {ins.monthly_cap}</span></div>
                <div className="rhq-meter" role="meter" aria-valuemin={0} aria-valuemax={ins.monthly_cap} aria-valuenow={ins.month_count} aria-label="Subscribers this month">
                  {Array.from({ length: ins.monthly_cap }, (_, i) => <i key={i} className={i < ins.month_count ? "on" : ""} />)}
                </div>
                <p className="tiny faint">{ins.month_count >= ins.monthly_cap ? "Limit reached. New subscribers count again next month." : `Room for ${ins.monthly_cap - ins.month_count} more, worth up to ${usd((ins.monthly_cap - ins.month_count) * ins.cash_reward_usd)}.`}</p>
              </div>
            </section>

            <section className="rhq-card pad rhq-unl" aria-labelledby="rhq-unlocks">
              <div className="rhq-card-head"><div><h2 id="rhq-unlocks">Unlocking soon</h2><p className="tiny faint">Held {d.hold_days} days in case of a refund</p></div></div>
              {!ins.unlocks.length ? <p className="small muted">Nothing held right now. When a friend subscribes, their {usd(ins.cash_reward_usd)} shows up here with the day it unlocks.</p> : (
                <ol className="rhq-unlocks">
                  {ins.unlocks.slice(0, 6).map((u, i) => {
                    const left = daysUntil(u.at);
                    return (
                      <li key={i}>
                        <span className="rhq-unlock-bar"><i style={{ width: `${Math.max(4, 100 - (left / d.hold_days) * 100)}%` }} /></span>
                        <b>{usd(u.usd)}</b>
                        <span className="tiny muted nowrap">{left ? `in ${left} day${left === 1 ? "" : "s"}` : "today"} · {short(u.at)}</span>
                      </li>
                    );
                  })}
                </ol>
              )}
            </section>

            <ShareKit code={d.code} reward={d.reward} />

            <FriendsTable friends={d.friends} />
          </div>
        </>
      )}

      {asking && d && <PayoutModal d={d} onClose={() => setAsking(false)} onDone={() => { setAsking(false); load(); toast("Payout requested. We'll email you when it's sent.", "ok"); }} />}
    </div>
  );
}

// ---- pieces ---------------------------------------------------------------------------------------------------

function Legend({ items }: { items: [string, string][] }) {
  return (
    <ul className="rhq-legend" aria-label="Legend">
      {items.map(([l, c]) => <li key={l}><i style={{ background: c }} />{l}</li>)}
    </ul>
  );
}

function Kpi({ label, value, before, series, hint, money }: { label: string; value: number; before: number | null; series: number[]; hint: string; money?: boolean }) {
  const delta = before == null ? null : value - before;
  const max = Math.max(1, ...series);
  const n = series.length;
  const pts = series.map((v, i) => `${(i / Math.max(1, n - 1)) * 100},${28 - (v / max) * 24}`).join(" ");
  return (
    <div className="rhq-kpi">
      <div className="label">{label}</div>
      <div className="row" style={{ alignItems: "baseline", gap: 8 }}>
        <div className="value">{money ? usd(value) : fmt(value)}</div>
        {delta != null && (
          <span className={`rhq-delta ${delta > 0 ? "up" : delta < 0 ? "down" : ""}`} title="Compared with the period before">
            {delta !== 0 && <svg width="9" height="9" viewBox="0 0 10 10" aria-hidden><path d={delta > 0 ? "M5 1 9 8H1z" : "M5 9 1 2h8z"} fill="currentColor" /></svg>}{delta === 0 ? "no change" : <> {money ? usd(Math.abs(delta)) : Math.abs(delta)}</>}
          </span>
        )}
      </div>
      <svg className="rhq-spark" viewBox="0 0 100 30" preserveAspectRatio="none" aria-hidden>
        <polyline points={`0,30 ${pts} 100,30`} className="fill" />
        <polyline points={pts} className="line" vectorEffect="non-scaling-stroke" />
      </svg>
      <div className="sub">{hint}</div>
    </div>
  );
}

function GrowthChart({ all, shown }: { all: Day[]; shown: Day[] }) {
  const [ref, w] = useWidth<HTMLDivElement>();
  const [hover, setHover] = useState<number | null>(null);
  const h = w < 500 ? 220 : 330, pl = 34, pr = 12, pt = 12, pb = 26;
  // running totals over all history, then cut to the visible range
  const rows = useMemo(() => {
    let j = 0, s = 0;
    const cum = all.map((x) => { j += x.joins; s += x.subs; return { d: x.d, j, s }; });
    return cum.slice(cum.length - shown.length);
  }, [all, shown.length]);
  const yt = ticks(Math.max(1, ...rows.map((r) => r.j)));
  const top = yt[yt.length - 1];
  const iw = Math.max(1, w - pl - pr), ih = h - pt - pb;
  const x = (i: number) => pl + (rows.length < 2 ? iw / 2 : (i / (rows.length - 1)) * iw);
  const y = (v: number) => pt + ih - (v / top) * ih;
  const line = (k: "j" | "s") => rows.map((r, i) => `${i ? "L" : "M"}${x(i).toFixed(1)},${y(r[k]).toFixed(1)}`).join("");
  const area = (k: "j" | "s") => `${line(k)}L${x(rows.length - 1)},${y(0)}L${x(0)},${y(0)}Z`;
  const every = Math.max(1, Math.ceil(rows.length / Math.max(2, Math.floor(iw / 70))));
  const onMove = (e: React.PointerEvent) => {
    const r = (e.currentTarget as SVGElement).getBoundingClientRect();
    const i = Math.round(((e.clientX - r.left - pl) / iw) * (rows.length - 1));
    setHover(Math.max(0, Math.min(rows.length - 1, i)));
  };
  const hv = hover != null ? rows[hover] : null;
  const end = rows[rows.length - 1];
  const empty = !end.j;
  return (
    <div className="rhq-chart" ref={ref}>
      {empty && <div className="rhq-empty">No friends yet. When someone signs up with your link, this line starts climbing.</div>}
      {w > 0 && (
        <svg width={w} height={h} onPointerMove={onMove} onPointerLeave={() => setHover(null)} role="img"
          aria-label={`Running total: ${end.j} signed up and ${end.s} subscribed as of ${short(end.d)}`}>
          <defs>
            <linearGradient id="rhq-ga" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stopColor="var(--rhq-a)" stopOpacity=".22" /><stop offset="1" stopColor="var(--rhq-a)" stopOpacity="0" /></linearGradient>
            <linearGradient id="rhq-gb" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stopColor="var(--rhq-b)" stopOpacity=".32" /><stop offset="1" stopColor="var(--rhq-b)" stopOpacity="0" /></linearGradient>
            <filter id="rhq-glow" x="-10%" y="-30%" width="120%" height="160%"><feGaussianBlur stdDeviation="3" result="b" /><feMerge><feMergeNode in="b" /><feMergeNode in="SourceGraphic" /></feMerge></filter>
          </defs>
          {yt.map((t) => <g key={t}><line x1={pl} x2={w - pr} y1={y(t)} y2={y(t)} className="grid" /><text x={pl - 8} y={y(t) + 4} className="axis" textAnchor="end">{fmt(t)}</text></g>)}
          {rows.map((r, i) => (i % every === 0 ? <text key={r.d} x={x(i)} y={h - 6} className="axis" textAnchor={i === 0 ? "start" : "middle"}>{short(r.d)}</text> : null))}
          <path d={area("j")} fill="url(#rhq-ga)" />
          <path d={area("s")} fill="url(#rhq-gb)" />
          <path d={line("j")} className="ln" stroke="var(--rhq-a)" filter="url(#rhq-glow)" />
          <path d={line("s")} className="ln" stroke="var(--rhq-b)" filter="url(#rhq-glow)" />
          {!empty && <circle cx={x(rows.length - 1)} cy={y(end.j)} r={4} fill="var(--rhq-a)" className="dot" />}
          {!empty && <circle cx={x(rows.length - 1)} cy={y(end.s)} r={4} fill="var(--rhq-b)" className="dot" />}
          {hv && hover != null && (
            <g pointerEvents="none">
              <line x1={x(hover)} x2={x(hover)} y1={pt} y2={pt + ih} className="cross" />
              <circle cx={x(hover)} cy={y(hv.j)} r={5} fill="var(--rhq-a)" className="dot" />
              <circle cx={x(hover)} cy={y(hv.s)} r={5} fill="var(--rhq-b)" className="dot" />
            </g>
          )}
        </svg>
      )}
      {hv && hover != null && (
        <div className="rhq-tip" style={{ left: Math.min(Math.max(x(hover), 80), w - 80), top: 8 }}>
          <b>{short(hv.d)}</b>
          <span><i style={{ background: "var(--rhq-a)" }} />Signed up <b>{hv.j}</b></span>
          <span><i style={{ background: "var(--rhq-b)" }} />Subscribed <b>{hv.s}</b></span>
        </div>
      )}
    </div>
  );
}

function DailyChart({ days }: { days: Day[] }) {
  const [ref, w] = useWidth<HTMLDivElement>();
  const [hover, setHover] = useState<number | null>(null);
  const h = 190, pl = 34, pr = 8, pt = 10, pb = 26;
  const yt = ticks(Math.max(1, ...days.map((x) => x.visits)));
  const top = yt[yt.length - 1];
  const iw = Math.max(1, w - pl - pr), ih = h - pt - pb;
  const band = iw / days.length;
  const bw = Math.max(2, Math.min(24, band - 2));
  const y = (v: number) => pt + ih - (v / top) * ih;
  const every = Math.max(1, Math.ceil(days.length / Math.max(2, Math.floor(iw / 70))));
  const r = Math.min(4, bw / 2);
  const bar = (cx: number, v: number) => {
    const x0 = cx - bw / 2, y0 = y(v), base = y(0);
    const hh = base - y0;
    if (hh <= 0) return "";
    const rr = Math.min(r, hh);
    return `M${x0},${base}V${y0 + rr}Q${x0},${y0} ${x0 + rr},${y0}H${x0 + bw - rr}Q${x0 + bw},${y0} ${x0 + bw},${y0 + rr}V${base}Z`;
  };
  const hv = hover != null ? days[hover] : null;
  const total = days.reduce((s, x) => s + x.visits, 0);
  return (
    <div className="rhq-chart" ref={ref}>
      {w > 0 && (
        <svg width={w} height={h} role="img" aria-label={`${total} link visits in this range`} onPointerLeave={() => setHover(null)}>
          <defs>
            <linearGradient id="rhq-bar" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stopColor="var(--rhq-b)" /><stop offset="1" stopColor="var(--rhq-b)" stopOpacity=".45" /></linearGradient>
          </defs>
          {yt.map((t) => <g key={t}><line x1={pl} x2={w - pr} y1={y(t)} y2={y(t)} className="grid" /><text x={pl - 8} y={y(t) + 4} className="axis" textAnchor="end">{fmt(t)}</text></g>)}
          {days.map((dd, i) => {
            const cx = pl + band * i + band / 2;
            return (
              <g key={dd.d} onPointerEnter={() => setHover(i)}>
                <rect x={pl + band * i} y={pt} width={band} height={ih} fill="transparent" />
                {hover === i && <rect x={pl + band * i} y={pt} width={band} height={ih} className="hoverband" />}
                <path d={bar(cx, dd.visits)} fill="url(#rhq-bar)" opacity={hover == null || hover === i ? 1 : 0.5} />
                {dd.joins > 0 && <circle cx={cx} cy={y(0) - 0} r={3} fill="var(--rhq-a)" className="dot" />}
                {i % every === 0 && <text x={cx} y={h - 6} className="axis" textAnchor={i === 0 ? "start" : "middle"}>{short(dd.d)}</text>}
              </g>
            );
          })}
        </svg>
      )}
      {!total && <div className="rhq-empty">No visits in this range yet. Share your link and they show up here the same day.</div>}
      {hv && hover != null && (
        <div className="rhq-tip" style={{ left: Math.min(Math.max(pl + band * hover + band / 2, 80), w - 80), top: 4 }}>
          <b>{short(hv.d)}</b>
          <span><i style={{ background: "var(--rhq-b)" }} />Visits <b>{hv.visits}</b></span>
          <span><i style={{ background: "var(--rhq-a)" }} />Sign-ups <b>{hv.joins}</b></span>
          <span>Subscribed <b>{hv.subs}</b></span>
        </div>
      )}
      <p className="tiny faint rhq-note"><i className="rhq-key-dot" aria-hidden /> marks a day someone signed up</p>
    </div>
  );
}

function Funnel({ steps }: { steps: [string, number][] }) {
  const max = Math.max(1, steps[0][1], ...steps.map((s) => s[1]));
  return (
    <ol className="rhq-funnel">
      {steps.map(([label, n], i) => (
        <li key={label}>
          <div className="row"><span className="grow small">{label}</span><b>{fmt(n)}</b>
            {i > 0 && <span className="tiny faint rhq-conv">{pct(n, steps[i - 1][1])}</span>}</div>
          <span className="rhq-funnel-bar"><i style={{ width: `${Math.max(n ? 3 : 0, (n / max) * 100)}%`, opacity: 1 - i * 0.18 }} /></span>
        </li>
      ))}
    </ol>
  );
}

function StatusRing({ counts, total }: { counts: Record<string, number>; total: number }) {
  const [hover, setHover] = useState<string | null>(null);
  const size = 150, r = 58, sw = 14, c = 2 * Math.PI * r;
  const parts = STATUS.filter((s) => counts[s.id]);
  const gap = parts.length > 1 ? 3 : 0;
  let off = 0;
  const shown = hover ? STATUS_OF[hover] : null;
  return (
    <div className="rhq-ring">
      <svg width={size} height={size} viewBox={`0 0 ${size} ${size}`} role="img" aria-label={parts.map((p) => `${p.label} ${counts[p.id]}`).join(", ") || "No friends yet"}>
        <circle cx={size / 2} cy={size / 2} r={r} className="track" strokeWidth={sw} fill="none" />
        {parts.map((p) => {
          const len = (counts[p.id] / total) * c;
          const el = (
            <circle key={p.id} cx={size / 2} cy={size / 2} r={r} fill="none" stroke={p.color} strokeWidth={hover === p.id ? sw + 4 : sw}
              strokeDasharray={`${Math.max(0.5, len - gap)} ${c}`} strokeDashoffset={-off} transform={`rotate(-90 ${size / 2} ${size / 2})`}
              onPointerEnter={() => setHover(p.id)} onPointerLeave={() => setHover(null)} style={{ transition: "stroke-width .15s" }} />
          );
          off += len;
          return el;
        })}
        <text x={size / 2} y={size / 2 + 2} textAnchor="middle" className="ring-n">{shown ? counts[shown.id] : total}</text>
        <text x={size / 2} y={size / 2 + 20} textAnchor="middle" className="ring-l">{shown ? shown.label : "friends"}</text>
      </svg>
      <ul className="rhq-legend col">
        {STATUS.map((s) => (
          <li key={s.id} className={counts[s.id] ? "" : "zero"} onPointerEnter={() => setHover(s.id)} onPointerLeave={() => setHover(null)}>
            <i style={{ background: s.color }} /><span className="grow">{s.label}</span><b>{counts[s.id] ?? 0}</b>
          </li>
        ))}
      </ul>
    </div>
  );
}

function PayoutGauge({ d, onRequest }: { d: Data; onRequest: () => void }) {
  const min = d.min_payout_usd, have = d.available_usd;
  const f = Math.min(1, have / min);
  const size = 200, r = 78, sw = 12;
  const start = Math.PI * 0.8, sweep = Math.PI * 1.4; // a 252° arc, open at the bottom
  const pt = (a: number) => [size / 2 + r * Math.cos(a), size / 2 + r * Math.sin(a)];
  const arc = (from: number, to: number) => {
    const [x1, y1] = pt(from), [x2, y2] = pt(to);
    return `M${x1},${y1}A${r},${r} 0 ${to - from > Math.PI ? 1 : 0} 1 ${x2},${y2}`;
  };
  const toGo = Math.max(0, Math.ceil((min - have) / d.cash_reward_usd));
  return (
    <div className="rhq-gauge col">
      <svg width="100%" viewBox={`0 0 ${size} ${size * 0.82}`} role="meter" aria-valuemin={0} aria-valuemax={min} aria-valuenow={Math.min(have, min)} aria-label="Ready to pay out">
        <defs>
          <linearGradient id="rhq-gg" x1="0" y1="1" x2="1" y2="0"><stop offset="0" stopColor="var(--rhq-a)" /><stop offset="1" stopColor="var(--rhq-b)" /></linearGradient>
          <filter id="rhq-gglow" x="-20%" y="-20%" width="140%" height="140%"><feGaussianBlur stdDeviation="4" result="b" /><feMerge><feMergeNode in="b" /><feMergeNode in="SourceGraphic" /></feMerge></filter>
        </defs>
        <path d={arc(start, start + sweep)} className="track" strokeWidth={sw} fill="none" strokeLinecap="round" />
        {f > 0 && <path d={arc(start, start + sweep * Math.max(0.02, f))} stroke="url(#rhq-gg)" strokeWidth={sw} fill="none" strokeLinecap="round" filter="url(#rhq-gglow)" />}
        <text x={size / 2} y={size / 2 + 4} textAnchor="middle" className="g-n">{usd(have)}</text>
        <text x={size / 2} y={size / 2 + 24} textAnchor="middle" className="g-l">ready of {usd(min)}</text>
      </svg>
      <dl className="rhq-facts">
        <div><dt>Held</dt><dd>{usd(d.pending_usd)}</dd></div>
        <div><dt>Paid out</dt><dd>{usd(d.paid_usd)}</dd></div>
      </dl>
      {d.open_payout ? (
        <p className="small muted"><b style={{ color: "var(--text)" }}>{usd(d.open_payout.amount_usd)}</b> on its way, requested {short(d.open_payout.requested_at)}.</p>
      ) : (
        <>
          <button className="btn primary" disabled={!d.can_request} onClick={onRequest}>{d.can_request ? `Request ${usd(have)}` : "Request payout"}</button>
          {toGo > 0 && <p className="tiny faint" style={{ textAlign: "center" }}>{toGo} more subscriber{toGo === 1 ? "" : "s"} to unlock your payout</p>}
        </>
      )}
    </div>
  );
}

function ShareKit({ code, reward }: { code: string; reward: number }) {
  const { toast } = useApp();
  const link = inviteLink(code);
  const lines = [
    `I edit my videos with SEKT now: drop in raw clips, say what you want, done. You get ${reward} free AI edits with my link: ${link}`,
    `This AI video editor cuts my clips into Reels and Shorts in about a minute. ${reward} free AI edits here: ${link}`,
    `Edited with SEKT. Try it free: ${link}`,
  ];
  const [pick, setPick] = useState(0);
  const msg = lines[pick];
  const copy = async (text: string, what: string) => {
    try { await navigator.clipboard.writeText(text); toast(`${what} copied`, "ok"); }
    catch { toast("Couldn't copy. Select it and copy it.", "error"); }
  };
  const enc = encodeURIComponent;
  const targets: [string, string][] = [
    ["X", `https://x.com/intent/post?text=${enc(msg)}`],
    ["WhatsApp", `https://wa.me/?text=${enc(msg)}`],
    ["Facebook", `https://www.facebook.com/sharer/sharer.php?u=${enc(link)}`],
    ["Email", `mailto:?subject=${enc("Try SEKT, the AI video editor")}&body=${enc(msg)}`],
  ];
  return (
    <section className="rhq-card pad rhq-span3 col" style={{ gap: 12 }} aria-labelledby="rhq-share">
      <div className="rhq-card-head"><div><h2 id="rhq-share">Share kit</h2><p className="tiny faint">Ready-made posts with your link in them</p></div></div>
      <div className="invite-link">
        <input className="input tc" readOnly value={link} onFocus={(e) => e.currentTarget.select()} aria-label="Your invite link" />
        <button className="btn primary" onClick={() => copy(link, "Invite link")}><Icon name="copy" size={15} /> Copy link</button>
      </div>
      <div className="seg-toggle" role="radiogroup" aria-label="Message" style={{ alignSelf: "flex-start" }}>
        {["Friendly", "Pitch", "Caption"].map((l, i) => <button key={l} role="radio" aria-checked={pick === i} className={pick === i ? "on" : ""} onClick={() => setPick(i)}>{l}</button>)}
      </div>
      <p className="rhq-msg small">{msg}</p>
      <div className="row" style={{ flexWrap: "wrap", gap: 8 }}>
        <button className="btn" onClick={() => copy(msg, "Message")}><Icon name="copy" size={15} /> Copy message</button>
        {targets.map(([n, href]) => <a key={n} className="btn" href={href} target="_blank" rel="noopener noreferrer">{n}</a>)}
      </div>
    </section>
  );
}

function FriendsTable({ friends }: { friends: Data["friends"] }) {
  const [filter, setFilter] = useState("all");
  const [q, setQ] = useState("");
  const [limit, setLimit] = useState(25);
  const counts = useMemo(() => friends.reduce<Record<string, number>>((m, f) => ({ ...m, [f.status]: (m[f.status] ?? 0) + 1 }), {}), [friends]);
  const rows = friends.filter((f) => (filter === "all" || f.status === filter) && (!q || f.name.toLowerCase().includes(q.toLowerCase())));
  const tabs = [["all", "All", friends.length], ...STATUS.filter((s) => counts[s.id]).map((s) => [s.id, s.label, counts[s.id]])] as [string, string, number][];
  return (
    <section className="rhq-card pad rhq-span3 col" style={{ gap: 12 }} aria-labelledby="rhq-friends">
      <div className="rhq-card-head" style={{ flexWrap: "wrap" }}>
        <div><h2 id="rhq-friends">Friends</h2><p className="tiny faint">Emails are partly hidden to keep your friends' addresses private</p></div>
        {friends.length > 0 && <input className="input rhq-search" type="search" placeholder="Search friends" value={q} onChange={(e) => setQ(e.target.value)} aria-label="Search friends" />}
      </div>
      {!friends.length ? <p className="small muted">Nobody has joined with your link yet. Friends show up here the moment they sign up.</p> : (
        <>
          <div className="chips" role="tablist" aria-label="Filter by status">
            {tabs.map(([id, l, n]) => <button key={id} role="tab" aria-selected={filter === id} className={`chip click ${filter === id ? "accent" : ""}`} onClick={() => setFilter(id)}>{l} · {n}</button>)}
          </div>
          <div className="table-wrap">
            <table className="table ref-table">
              <thead><tr><th>Friend</th><th className="ref-joined">Joined</th><th>Status</th></tr></thead>
              <tbody>
                {rows.slice(0, limit).map((f, i) => {
                  const s = STATUS_OF[f.status];
                  return (
                    <tr key={i}>
                      <td>{f.name}</td>
                      <td className="nowrap ref-joined tc">{f.joined_at ? short(f.joined_at) : ""}</td>
                      <td><span className="rhq-status"><i style={{ background: s?.color }} />{s?.label ?? f.status}{f.status === "pending" && f.available_at ? <span className="faint"> · unlocks {short(f.available_at)}</span> : null}</span></td>
                    </tr>
                  );
                })}
                {!rows.length && <tr><td colSpan={3} className="small muted">No friends match.</td></tr>}
              </tbody>
            </table>
          </div>
          {rows.length > limit && <button className="btn" style={{ alignSelf: "center" }} onClick={() => setLimit((n) => n + 50)}>Show more ({rows.length - limit} left)</button>}
        </>
      )}
    </section>
  );
}
