import { isApp } from "../native";
import { useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { api } from "../api";
import { useApp } from "../App";
import { checkoutFailed, money, usePlay } from "../billing";
import { trackNewPayments } from "../consent";
import { Icon } from "../components/Icon";
import Modal from "../components/Modal";

type Billing = {
  plan: string; plan_until: string | null; can_checkout: boolean; mode: string; portal: boolean;
  subscription: { plan: string; period: string; amount: number; currency?: string; status: string; mode: string; paid_until?: string;
    cancelled_at?: string; provider?: string } | null;
  payments: { id: string; plan: string; period: string; amount_gross: number; currency?: string; mode: string; item_name: string;
    created_at: string }[];
};

const NAMES: Record<string, string> = { free: "Free", creator: "Creator", pro: "Pro" };
const day = (iso?: string | null) => (iso ? new Date(iso).toLocaleDateString("en-ZA", { day: "numeric", month: "short", year: "numeric" }) : "");

export default function BillingSection() {
  const { me, reloadMe, toast } = useApp();
  const [b, setB] = useState<Billing | null>(null);
  const play = usePlay();
  const [confirm, setConfirm] = useState(false);
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    let tries = 0;
    let timer: number | undefined;
    const returned = new URLSearchParams(window.location.search).get("billing") === "done" && !checkoutFailed();
    if (returned) toast("Payment received. Your plan switches on as soon as Dodo Payments confirms it.", "ok");
    const load = async () => {
      const r = await api<Billing>("/api/billing").catch(() => null);
      if (r) {
        setB(r);
        trackNewPayments(r.payments); // Google Ads purchase conversion (cookie consent only, each payment once)
      }
      // Dodo confirms in the background; check a few times after checkout
      if (returned && r?.plan === "free" && tries++ < 10) timer = window.setTimeout(load, 3000);
      else if (returned && r && r.plan !== "free") reloadMe();
    };
    load();
    return () => window.clearTimeout(timer);
  }, [reloadMe, toast]);

  const cancel = async () => {
    setBusy(true);
    try {
      setB(await api<Billing>("/api/billing/cancel", { body: {} }));
      toast("Subscription cancelled. You won't be charged again.", "ok");
      setConfirm(false);
    } catch (e: any) {
      toast(e.message, "error");
    } finally {
      setBusy(false);
    }
  };

  const manage = async () => {
    setBusy(true);
    try {
      const r = await api<{ url: string }>("/api/billing/portal", { body: {} });
      window.open(r.url, "_blank", "noopener,noreferrer");
    } catch (e: any) {
      toast(e.message, "error");
    } finally {
      setBusy(false);
    }
  };

  const sub = b?.subscription;
  // sandbox (test) payments are labelled for admins and on the staging copy only, never for the public
  const showTest = !!me?.is_admin || b?.mode === "sandbox";
  const active = sub?.status === "active";
  return (
    <section className="glass pad col" style={{ gap: 12 }}>
      <div className="row"><Icon name="sparkles" /><h2 className="grow">Plan & billing</h2>
        <span className="chip violet">{NAMES[b?.plan ?? "free"] ?? b?.plan}</span>
        {showTest && sub?.mode === "sandbox" && <span className="chip amber tiny">sandbox test</span>}</div>
      {!b ? <div className="small faint">Loading…</div> : b.plan === "free" ? (
        <p className="muted small">You're on the Free plan. Creator and Pro include a monthly allowance of AI edits and much more room.{b.can_checkout ? "" : " They're coming soon."}</p>
      ) : (
        <p className="muted small">
          {active ? <>Renews automatically ({sub!.period === "month" ? "monthly" : "yearly"}, {sub!.provider === "play" ? "through Google Play" : `${money(sub!.amount, sub!.currency)} plus any sales tax`}). </> : <>Cancelled, so you won't be charged again. </>}
          Paid up until <b>{day(b.plan_until)}</b>.
        </p>
      )}
      <div className="row wrap">
        {(!isApp || play.enabled) && <Link className="btn" to="/pricing">{b?.plan === "free" ? "See plans" : "Compare plans"}</Link>}
        {sub?.provider === "play" && <a className="btn ghost" href="https://play.google.com/store/account/subscriptions?package=sekt.ai" target="_blank" rel="noopener noreferrer">Manage in Google Play</a>}
        {!isApp && b?.portal && <button className="btn ghost" disabled={busy} onClick={manage}>Card and invoices</button>}
        {active && <button className="btn ghost danger" onClick={() => setConfirm(true)}>Cancel subscription</button>}
      </div>
      {!!b?.payments.length && (
        <table className="table">
          <thead><tr><th>Date</th><th>What</th><th>Amount</th></tr></thead>
          <tbody>{b.payments.map((p) => (
            <tr key={p.id}><td>{day(p.created_at)}</td><td>{p.item_name}{showTest && p.mode === "sandbox" ? " (test)" : ""}</td><td>{money(p.amount_gross, p.currency)}</td></tr>
          ))}</tbody>
        </table>
      )}
      {!isApp && <p className="tiny faint">Payments are processed by Dodo Payments, our merchant of record, so charges show as Dodo Payments on your statement. We never see your card number.</p>}
      {confirm && (
        <Modal onClose={() => setConfirm(false)}>
          <h2>Cancel your subscription?</h2>
          <p className="muted">You won't be charged again. You keep {NAMES[b?.plan ?? ""]} until {day(b?.plan_until)}, then your account moves to the Free plan. Your projects and exports stay.</p>
          <div className="row" style={{ justifyContent: "flex-end", marginTop: 14 }}>
            <button className="btn ghost" onClick={() => setConfirm(false)}>Keep my plan</button>
            <button className="btn danger" disabled={busy} onClick={cancel}>{busy ? <span className="spinner" /> : "Cancel subscription"}</button>
          </div>
        </Modal>
      )}
    </section>
  );
}
