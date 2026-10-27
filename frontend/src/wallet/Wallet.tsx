import { useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { api } from "../api";
import { useApp } from "../App";
import { startTopup, type Pack } from "../billing";
import { Icon } from "../components/Icon";
import BillingSection from "../pages/BillingSection";
import { useTitle } from "../title";

type Credits = { plan: number; free: number; topup: number; total: number; allowance: number; capacity: number; plan_refilled_at?: string | null };
type Entry = { id: string; delta: number; reason: string; bucket: string; balance_after: number; model?: string; created_at: string };
type WalletData = { credits: Credits; history: Entry[]; packs: Pack[]; can_checkout: boolean };

const REASONS: Record<string, string> = {
  signup: "Welcome credits", plan_allowance: "Monthly plan credits", topup_purchase: "Credit pack",
  ai_edit: "AI edit", test: "Adjustment",
};
const day = (iso?: string | null) => (iso ? new Date(iso).toLocaleDateString("en-ZA", { day: "numeric", month: "short", year: "numeric" }) : "");

/** Fraction of the current credits that's left (0..1). */
export function creditsLeft(c: { total: number; capacity?: number } | null | undefined) {
  if (!c) return 0;
  const cap = Math.max(c.capacity ?? c.total, c.total, 1);
  return c.total / cap;
}

/** The wallet button in the top right: balance plus a bar that runs down as credits are used. */
export function WalletChip({ compact = false }: { compact?: boolean }) {
  const { me } = useApp();
  if (!me?.credits) return null;
  const left = creditsLeft(me.credits);
  const low = me.credits.total === 0 ? "empty" : left < 0.2 ? "low" : "";
  return (
    <Link to="/wallet" className={`wallet-chip ${low} ${compact ? "compact" : ""}`} title="Your wallet: AI credits">
      <Icon name="wand" size={15} />
      <span className="wallet-amount"><b>{me.credits.total}</b>{!compact && <> credit{me.credits.total === 1 ? "" : "s"}</>}</span>
      <span className="wallet-bar" aria-hidden="true"><i style={{ width: `${Math.round(left * 100)}%` }} /></span>
      {!compact && <span className="wallet-cta">{me.credits.total === 0 ? "Top up" : "Wallet"}</span>}
    </Link>
  );
}

export function PackButtons({ packs, canBuy, label = "credits" }: { packs: Pack[]; canBuy: boolean; label?: string }) {
  const { toast } = useApp();
  const [busy, setBusy] = useState("");
  const buy = async (id: string) => {
    setBusy(id);
    try {
      await startTopup(id);
    } catch (e: any) {
      toast(e.message, "error");
      setBusy("");
    }
  };
  return (
    <div className="pack-row">
      {packs.map((p) => (
        <button key={p.id} className="pack" disabled={!canBuy || !!busy} onClick={() => buy(p.id)} title={canBuy ? `Charged as R${p.zar}` : "Coming soon"}>
          <b>{p.credits}</b><span>{label}</span><em>{busy === p.id ? <span className="spinner" /> : canBuy ? `$${p.usd}` : "Soon"}</em>
        </button>
      ))}
    </div>
  );
}

export default function WalletPage() {
  useTitle("Wallet");
  const { me, reloadMe, toast } = useApp();
  const [w, setW] = useState<WalletData | null>(null);

  useEffect(() => {
    const load = () => api<WalletData>("/api/wallet").then(setW).catch((e) => toast(e.message, "error"));
    load();
    const back = new URLSearchParams(window.location.search).get("billing");
    if (back === "topup") {
      toast("Payment received. Your credits appear as soon as PayFast confirms it.", "ok");
      let n = 0;
      const t = window.setInterval(() => { load(); reloadMe(); if (++n > 8) window.clearInterval(t); }, 3000);
      return () => window.clearInterval(t);
    }
  }, [toast, reloadMe]);

  const c: Credits | null = w?.credits ?? (me?.credits as Credits | null) ?? null;
  const left = creditsLeft(c);
  return (
    <>
      <div className="topbar"><div className="grow"><h1>Wallet</h1><div className="muted">Your AI credits, credit packs and plan.</div></div></div>
      <div className="wallet-grid">
        <section className="glass pad col wallet-balance" style={{ gap: 14 }}>
          <div className="row"><Icon name="wand" /><h2 className="grow">AI credits</h2>{c && c.total === 0 && <span className="chip amber">Empty</span>}</div>
          <div className="wallet-big"><b>{c?.total ?? "–"}</b><span>credits left</span></div>
          <div className={`wallet-progress ${c && (c.total === 0 ? "empty" : left < 0.2 ? "low" : "")}`}><i style={{ width: `${Math.round(left * 100)}%` }} /></div>
          {c && <div className="small muted">{c.total} of {c.capacity ?? c.total} left{c.allowance > 0 && c.plan_refilled_at ? ` · monthly credits refill on ${day(nextRefill(c.plan_refilled_at))}` : ""}</div>}
          {c && (
            <div className="credit-buckets">
              {c.allowance > 0 && <div><b>{c.plan}</b><span>monthly plan credits</span></div>}
              <div><b>{c.topup}</b><span>bought credits (never expire)</span></div>
              <div><b>{c.free}</b><span>welcome credits</span></div>
            </div>
          )}
          <p className="tiny faint">One credit per AI edit, two with Opus. Instant edits and styles are free, and failed edits never cost credits. Plan credits are used first, then bought credits, then welcome credits.</p>
        </section>

        <section className="glass pad col" style={{ gap: 12 }}>
          <div className="row"><Icon name="plus" /><h2 className="grow">Buy credits</h2></div>
          <p className="muted small">One-off packs, on any plan. They're added as soon as PayFast confirms the payment and don't expire.</p>
          {w && <PackButtons packs={w.packs} canBuy={w.can_checkout} />}
          <span className="tiny faint">Prices in US dollars, charged in rand through PayFast. We never see your card number.</span>
          {me?.plan === "free" && <Link className="btn" to="/pricing">Or get 150 credits every month with Creator</Link>}
        </section>

        <BillingSection />

        <section className="glass pad col wallet-history" style={{ gap: 10 }}>
          <div className="row"><Icon name="clock" /><h2 className="grow">History</h2></div>
          {!w?.history.length ? <div className="small faint">Nothing yet.</div> : (
            <div className="table-wrap">
              <table className="table">
                <thead><tr><th>Date</th><th>What</th><th style={{ textAlign: "right" }}>Credits</th><th style={{ textAlign: "right" }}>Balance</th></tr></thead>
                <tbody>{w.history.map((h) => (
                  <tr key={h.id}>
                    <td className="nowrap">{day(h.created_at)}</td>
                    <td>{REASONS[h.reason] ?? h.reason}{h.reason === "ai_edit" && h.model ? ` · ${h.model.includes("opus") ? "Opus" : "Sonnet"}` : ""}</td>
                    <td style={{ textAlign: "right" }} className={h.delta > 0 ? "pos" : "neg"}>{h.delta > 0 ? `+${h.delta}` : h.delta}</td>
                    <td style={{ textAlign: "right" }}>{h.balance_after}</td>
                  </tr>
                ))}</tbody>
              </table>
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
