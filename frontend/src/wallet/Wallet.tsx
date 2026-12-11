import { useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { api } from "../api";
import { useApp } from "../App";
import { checkoutFailed, startTopup, takePendingCheckout, usePlay, type Pack } from "../billing";
import { celebrate } from "../celebrate";
import { isApp } from "../native";
import { Icon } from "../components/Icon";
import BillingSection from "../pages/BillingSection";
import { useTitle } from "../title";
import { inviteLink } from "../referral";

type Credits = { plan: number; free: number; topup: number; total: number; allowance: number; capacity: number; plan_refilled_at?: string | null };
type Entry = { id: string; delta: number; reason: string; bucket: string; balance_after: number; model?: string; created_at: string };
type WalletData = { credits: Credits; history: Entry[]; packs: Pack[]; can_checkout: boolean };

const REASONS: Record<string, string> = {
  signup: "Welcome credits", plan_allowance: "Monthly plan credits", topup_purchase: "Credit pack",
  ai_edit: "AI edit", test: "Adjustment", referral_joined: "Friend's invite", referral_reward: "A friend joined",
};
const day = (iso?: string | null) => (iso ? new Date(iso).toLocaleDateString("en-ZA", { day: "numeric", month: "short", year: "numeric" }) : "");

/** Fraction of the current credits that's left (0..1). */
export function creditsLeft(c: { total: number; capacity?: number } | null | undefined) {
  if (!c) return 0;
  const cap = Math.max(c.capacity ?? c.total, c.total, 1);
  return c.total / cap;
}

/** A ring that empties as credits are used. */
export function CreditRing({ left, size = 22, stroke = 3, tone = "" }: { left: number; size?: number; stroke?: number; tone?: string }) {
  const r = (size - stroke) / 2;
  const c = 2 * Math.PI * r;
  return (
    <svg className={`credit-ring ${tone}`} width={size} height={size} viewBox={`0 0 ${size} ${size}`} aria-hidden="true">
      <circle cx={size / 2} cy={size / 2} r={r} fill="none" stroke="var(--active)" strokeWidth={stroke} />
      <circle cx={size / 2} cy={size / 2} r={r} fill="none" stroke="currentColor" strokeWidth={stroke}
        strokeLinecap="round" strokeDasharray={c} strokeDashoffset={c * (1 - Math.max(0, Math.min(1, left)))}
        transform={`rotate(-90 ${size / 2} ${size / 2})`} style={{ transition: "stroke-dashoffset .5s ease" }} />
    </svg>
  );
}

const toneOf = (c: { total: number; capacity?: number }) => (c.total === 0 ? "empty" : creditsLeft(c) < 0.2 ? "low" : "");

/** The wallet button in the top right: a ring that empties as credits are used, the balance, and a top-up "+". */
export function WalletChip({ compact = false }: { compact?: boolean }) {
  const { me } = useApp();
  if (!me?.credits) return null;
  const tone = toneOf(me.credits);
  const n = me.credits.total;
  return (
    <Link to="/wallet" className={`wallet-chip ${tone} ${compact ? "compact" : ""}`}
      title={`${n} AI credit${n === 1 ? "" : "s"} left · open your wallet`} aria-label={`Wallet: ${n} credits left`}>
      <CreditRing left={creditsLeft(me.credits)} size={compact ? 20 : 24} tone={tone} />
      <span className="wallet-amount"><b>{n}</b>{!compact && <span className="wallet-unit">credit{n === 1 ? "" : "s"}</span>}</span>
      <span className="wallet-plus" aria-hidden="true"><Icon name="plus" size={compact ? 12 : 13} /></span>
    </Link>
  );
}

export function PackButtons({ packs, canBuy, label = "credits", prices = {}, onBought }: {
  packs: Pack[]; canBuy: boolean; label?: string; prices?: Record<string, string>; onBought?: () => void;
}) {
  const { toast } = useApp();
  const [busy, setBusy] = useState("");
  const buy = async (id: string) => {
    setBusy(id);
    try {
      const r = await startTopup(id); // website: Dodo's checkout page, then back to the wallet; app: Google Play
      if (r === "paid") return;
      toast(`${packs.find((p) => p.id === id)?.credits ?? ""} credits added. Thank you!`, "ok");
      onBought?.();
    } catch (e: any) {
      if (!/cancel/i.test(e?.message || "")) toast(e.message, "error");
    } finally {
      setBusy("");
    }
  };
  const best = packs.length > 1 ? packs.reduce((a, b) => (b.usd / b.credits < a.usd / a.credits ? b : a)) : null;
  return (
    <div className="pack-row">
      {packs.map((p) => (
        <button key={p.id} className={`pack ${best?.id === p.id ? "best" : ""}`} disabled={!canBuy || !!busy} onClick={() => buy(p.id)} title={canBuy ? (isApp ? "Through Google Play" : "Checkout by Dodo Payments") : "Coming soon"}>
          {best?.id === p.id && <span className="pack-tag">Best value</span>}
          <b>{p.credits}</b><span>{label}</span>
          <em>{busy === p.id ? <span className="spinner" /> : canBuy ? (prices[`credits_${p.id}`] ?? `$${p.usd}`) : "Soon"}</em>
          <small>{(p.usd / p.credits * 100).toFixed(1)}¢ each</small>
        </button>
      ))}
    </div>
  );
}

type Arrival = { state: "waiting" | "slow" | "arrived"; kind: "plan" | "topup"; plan?: string; item?: string };
const cap1 = (x?: string) => (x ? x[0].toUpperCase() + x.slice(1) : "");

/** Shown after checkout until the purchase is in the account. */
function ArrivalBanner({ a, onClose }: { a: Arrival; onClose: () => void }) {
  const what = a.kind === "plan" ? "plan" : "credits";
  if (a.state === "arrived") {
    return (
      <div className="arrival arrived" role="status">
        <span className="arrival-icon" aria-hidden="true"><Icon name="sparkles" size={18} /></span>
        <div className="grow">
          <b>{a.kind === "plan" ? `You're on ${cap1(a.plan)}. Thank you!` : "Your credits are in. Thank you!"}</b>
          <div className="small muted">{a.kind === "plan"
            ? "Your monthly AI edits are in your wallet, and AI voiceover, no watermark and the bigger limits are switched on."
            : `${a.item?.replace(/^SEKT /, "") || "Your credits"} added. Bought credits never expire.`}</div>
        </div>
        <Link to="/" className="btn sm primary">Start editing</Link>
        <button className="btn sm ghost icon" onClick={onClose} aria-label="Dismiss"><Icon name="x" size={14} /></button>
      </div>
    );
  }
  return (
    <div className="arrival" role="status" aria-live="polite">
      <span className="spinner" aria-hidden="true" />
      <div className="grow">
        <b>{a.state === "waiting" ? "Confirming your payment..." : "Your payment isn't confirmed yet"}</b>
        <div className="small muted">{a.state === "waiting"
          ? `This usually takes a few seconds. Your ${what} will appear here as soon as it does.`
          : <>This can take a few minutes. Keep this page open and it updates by itself. If you were charged and nothing shows within an hour, <Link to="/support">contact support</Link>.</>}</div>
      </div>
    </div>
  );
}

export default function WalletPage() {
  useTitle("Wallet");
  const { me, reloadMe, toast } = useApp();
  const [w, setW] = useState<WalletData | null>(null);
  const play = usePlay(() => { reloadMe(); api<WalletData>("/api/wallet").then(setW).catch(() => {}); });

  const [arrival, setArrival] = useState<Arrival | null>(null);
  const [billingKey, setBillingKey] = useState(0);

  useEffect(() => {
    const load = () => api<WalletData>("/api/wallet").then(setW).catch((e) => toast(e.message, "error"));
    load();
    const back = new URLSearchParams(window.location.search).get("billing");
    if (back !== "done" && back !== "topup") return;
    const pending = takePendingCheckout();
    if (checkoutFailed()) {
      window.history.replaceState(null, "", window.location.pathname);
      toast("The payment didn't go through, so you haven't been charged. You can try again with another card.", "error");
      return;
    }
    // Paid at checkout. The plan or credits arrive when Dodo's webhook reaches us, usually within seconds:
    // check until it does, then celebrate.
    const kind = pending?.kind ?? (back === "topup" ? "topup" : "plan");
    const since = (pending?.at ?? Date.now() - 30 * 60 * 1000) - 2 * 60 * 1000;
    setArrival({ state: "waiting", kind });
    let stopped = false, tries = 0, timer = 0;
    const check = async () => {
      if (stopped) return;
      tries++;
      try {
        const b = await api<{ payments: { id: string; plan?: string | null; item_name?: string; created_at: string }[] }>("/api/billing");
        const hit = b.payments.find((p) => Date.parse(p.created_at) >= since && (kind === "plan" ? !!p.plan : !p.plan));
        if (hit) {
          window.history.replaceState(null, "", window.location.pathname);
          await Promise.all([load(), reloadMe()]);
          setBillingKey((k) => k + 1);
          setArrival({ state: "arrived", kind, plan: hit.plan ?? undefined, item: hit.item_name });
          celebrate();
          return;
        }
      } catch { /* keep trying */ }
      if (tries === 40) setArrival({ state: "slow", kind });
      if (tries < 80) timer = window.setTimeout(check, tries < 40 ? 2500 : 15000);
    };
    timer = window.setTimeout(check, 800);
    return () => { stopped = true; window.clearTimeout(timer); };
  }, [toast, reloadMe]);

  const c: Credits | null = w?.credits ?? (me?.credits as Credits | null) ?? null;
  const left = creditsLeft(c);
  const tone = c ? toneOf(c) : "";
  const cap = Math.max(c?.capacity ?? c?.total ?? 0, c?.total ?? 0, 1);
  const month = new Date().toISOString().slice(0, 7);
  const usedMonth = (w?.history ?? []).filter((h) => h.delta < 0 && h.created_at.startsWith(month)).reduce((n, h) => n - h.delta, 0);
  const pools = c ? [
    { k: "plan", n: c.plan, label: "Monthly plan", note: c.allowance > 0 && c.plan_refilled_at ? `refills ${day(nextRefill(c.plan_refilled_at))}` : "with Creator or Pro", cls: "wp-plan" },
    { k: "topup", n: c.topup, label: "Bought", note: "never expire", cls: "wp-top" },
    { k: "free", n: c.free, label: "Welcome", note: "free with sign-up", cls: "wp-free" },
  ] : [];
  return (
    <>
      {!isApp && <div className="topbar"><div className="grow"><h1>Wallet</h1><div className="muted">Your AI credits, credit packs and plan.</div></div></div>}

      {arrival && <ArrivalBanner a={arrival} onClose={() => setArrival(null)} />}

      <section className={`glass wallet-hero ${tone}`}>
        <div className="wallet-gauge">
          <CreditRing left={left} size={168} stroke={12} tone={tone} />
          <div className="wallet-gauge-num"><b>{c?.total ?? "–"}</b><span>credits left</span></div>
        </div>
        <div className="wallet-hero-body">
          <div className="row" style={{ gap: 8 }}>
            <span className="chip violet">{me?.plan === "free" || !me?.plan ? "Free plan" : `${me.plan[0].toUpperCase()}${me.plan.slice(1)} plan`}</span>
            {tone === "empty" && <span className="chip amber">Empty</span>}
            {tone === "low" && <span className="chip amber">Running low</span>}
          </div>
          <div className="wallet-pools">
            {pools.map((p) => (
              <div key={p.k} className="wallet-pool">
                <span className={`wp-dot ${p.cls}`} />
                <div><b>{p.n}</b><span>{p.label}</span><em>{p.note}</em></div>
              </div>
            ))}
          </div>
          {c && (
            <div className="wallet-stack" aria-hidden="true">
              {pools.map((p) => <i key={p.k} className={p.cls} style={{ width: `${(p.n / cap) * 100}%` }} />)}
            </div>
          )}
          <div className="wallet-facts small muted">
            <span><Icon name="wand" size={14} /> {usedMonth} used this month</span>
            <span><Icon name="sparkles" size={14} /> Instant edits and styles are free</span>
            <span><Icon name="check" size={14} /> Failed edits never cost credits</span>
          </div>
        </div>
      </section>

      <div className="wallet-grid">
        <section className="glass pad col" style={{ gap: 12 }}>
          <div className="row"><Icon name="plus" /><h2 className="grow">Top up</h2></div>
          <p className="muted small">One-off credit packs on any plan. They're added as soon as the payment goes through, and they never expire.</p>
          {w ? <PackButtons packs={w.packs} canBuy={isApp ? play.enabled : w.can_checkout} prices={play.prices}
            onBought={() => { reloadMe(); api<WalletData>("/api/wallet").then(setW).catch(() => {}); }} /> : <span className="spinner" />}
          <span className="tiny faint">Prices in US dollars, plus sales tax or VAT where it applies. Checkout by Dodo Payments, our merchant of record. We never see your card number.</span>
          {me?.plan === "free" && <Link className="btn wallet-upgrade" to="/pricing"><Icon name="sparkles" size={15} /> Creator: 150 AI edits a month and AI voiceover</Link>}
        </section>

        <InviteCard />

        <BillingSection key={billingKey} />

        <section className="glass pad col wallet-history" style={{ gap: 10 }}>
          <div className="row"><Icon name="clock" /><h2 className="grow">Activity</h2><span className="tiny faint">1 credit per AI edit, 2 with Opus</span></div>
          {!w?.history.length ? <div className="small faint">Nothing yet. Your credit activity shows up here.</div> : (
            <div className="wallet-feed">
              {w.history.map((h) => (
                <div key={h.id} className="wallet-item">
                  <span className={`wi-ico ${h.delta > 0 ? "pos" : "neg"}`}><Icon name={h.delta > 0 ? "plus" : "wand"} size={14} /></span>
                  <div className="grow" style={{ minWidth: 0 }}>
                    <div className="ellipsis">{REASONS[h.reason] ?? h.reason}{h.reason === "ai_edit" && h.model ? ` · ${h.model.includes("opus") ? "Opus" : "Sonnet"}` : ""}</div>
                    <div className="tiny faint">{day(h.created_at)} · balance {h.balance_after}</div>
                  </div>
                  <b className={h.delta > 0 ? "pos" : "neg"}>{h.delta > 0 ? `+${h.delta}` : h.delta}</b>
                </div>
              ))}
            </div>
          )}
        </section>
      </div>
    </>
  );
}

function nextRefill(iso: string) {
  const d = new Date(iso);
  d.setMonth(d.getMonth() + 1);
  return d.toISOString();
}

type Referrals = { code: string; reward: number; cash_reward_usd: number; joined: number; paying: number; pending_usd: number; available_usd: number; paid_usd: number };

/** Invite friends: they get free AI edits, you earn cash when they subscribe (api/referrals.py has the rules). */
function InviteCard() {
  const { toast } = useApp();
  const [r, setR] = useState<Referrals | null>(null);
  useEffect(() => { api<Referrals>("/api/referrals").then(setR).catch(() => {}); }, []);
  const link = r ? inviteLink(r.code) : "";
  const cash = r?.cash_reward_usd ?? 5;
  const copy = async () => {
    try { await navigator.clipboard.writeText(link); toast("Invite link copied", "ok"); }
    catch { toast("Couldn't copy. Select the link and copy it.", "error"); }
  };
  const earned = r ? r.pending_usd + r.available_usd + r.paid_usd : 0;
  return (
    <section className="glass pad col invite-card" style={{ gap: 12 }}>
      <div className="row"><Icon name="share" /><h2 className="grow">Refer and earn</h2><Link className="btn sm" to="/referrals">Your referrals</Link></div>
      <p className="muted small">Get <b>${cash} for every friend who subscribes</b> to a paid plan. They get {r?.reward ?? 5} free AI edits when they sign up.</p>
      {r ? (
        <>
          <div className="invite-link">
            <input className="input" readOnly value={link} onFocus={(e) => e.currentTarget.select()} aria-label="Your invite link" />
            <button className="btn primary" onClick={copy}><Icon name="copy" size={15} /> Copy</button>
          </div>
          <div className="small muted">{r.joined ? `${r.joined} friend${r.joined === 1 ? "" : "s"} joined · ${r.paying} subscribed · $${earned} earned` : "No friends have joined yet."}</div>
        </>
      ) : <span className="spinner" />}
    </section>
  );
}
