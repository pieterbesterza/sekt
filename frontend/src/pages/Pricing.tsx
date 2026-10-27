import { useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { api } from "../api";
import { useApp } from "../App";
import { Icon } from "../components/Icon";
import { startCheckout, startTopup, type Pack } from "../billing";

type Plan = {
  id: string; name: string; tagline: string; price_month: number; price_year: number; price_zar_month: number;
  price_zar_year: number; features: string[]; highlight: boolean;
};

export default function Pricing() {
  const { me, signedIn, toast } = useApp();
  const [plans, setPlans] = useState<Plan[]>([]);
  const [billing, setBilling] = useState(false);
  const [yearly, setYearly] = useState(true);
  const [mode, setMode] = useState("sandbox");
  const [packs, setPacks] = useState<Pack[]>([]);
  const [busy, setBusy] = useState("");
  useEffect(() => {
    api<{ plans: Plan[]; billing_enabled: boolean; payfast_mode: string; packs: Pack[] }>("/api/plans")
      .then((r) => { setPlans(r.plans); setBilling(r.billing_enabled); setMode(r.payfast_mode); setPacks(r.packs || []); })
      .catch(() => {});
  }, []);
  const current = me?.plan ?? "free";
  const canBuy = billing || !!me?.can_checkout; // admins and testers can try it before launch
  const testing = !billing && canBuy;
  const buy = async (plan: string) => {
    setBusy(plan);
    try {
      await startCheckout(plan, yearly ? "year" : "month");
    } catch (e: any) {
      toast(e.message, "error");
      setBusy("");
    }
  };
  useEffect(() => {
    if (new URLSearchParams(window.location.search).get("billing") === "cancelled") toast("Checkout cancelled. You haven't been charged.");
  }, [toast]);

  return (
    <div className="pricing-page">
      <div className="pricing-head">
        <h1>Plans</h1>
        <p className="muted">Start free with instant edits. Upgrade when you want AI to edit for you, with much more room to work.</p>
        {!billing && <div className="chip amber"><Icon name="clock" size={13} /> Paid plans are coming soon. Prices may change before launch.</div>}
        <div className="seg-toggle" role="group" aria-label="Billing period">
          <button className={!yearly ? "on" : ""} onClick={() => setYearly(false)} aria-pressed={!yearly}>Monthly</button>
          <button className={yearly ? "on" : ""} onClick={() => setYearly(true)} aria-pressed={yearly}>Yearly <span className="save">save 20%</span></button>
        </div>
      </div>
      <div className="plan-grid">
        {plans.map((p) => {
          const free = p.price_month === 0;
          const perMonth = yearly ? p.price_year / 12 : p.price_month;
          const isCurrent = signedIn && current === p.id;
          return (
            <section key={p.id} className={`glass plan-card ${p.highlight ? "highlight" : ""}`} aria-label={`${p.name} plan`}>
              {p.highlight && <span className="chip violet tiny plan-badge">Most popular</span>}
              <h2>{p.name}</h2>
              <p className="muted small">{p.tagline}</p>
              <div className="plan-price">
                <span className="amount">${Number.isInteger(perMonth) ? perMonth : perMonth.toFixed(2)}</span>
                <span className="muted small">{free ? "forever, during the beta" : "/ month"}</span>
              </div>
              <div className="tiny faint plan-billed">{free ? "No card needed" : yearly ? `$${p.price_year} billed yearly` : "Billed monthly · cancel any time"}</div>
              {isCurrent ? <button className="btn" disabled>Your plan</button>
                : free ? (signedIn ? <button className="btn" disabled>Included</button> : <Link className="btn" to="/signup">Start free</Link>)
                : !signedIn && billing ? <Link className={`btn ${p.highlight ? "primary" : ""}`} to="/signup">Get {p.name}</Link>
                : <button className={`btn ${p.highlight ? "primary" : ""}`} disabled={!canBuy || !!busy} title={canBuy ? undefined : "Coming soon"} onClick={() => buy(p.id)}>
                    {busy === p.id ? <span className="spinner" /> : !canBuy ? "Coming soon" : testing ? `Test checkout (${mode})` : `Upgrade to ${p.name}`}
                  </button>}
              <ul className="plan-features">
                {p.features.map((f) => <li key={f}><Icon name="check" size={15} /> <span>{f}</span></li>)}
              </ul>
            </section>
          );
        })}
      </div>
      {packs.length > 0 && (
        <section className="glass pad packs-section" aria-label="Credit packs">
          <div>
            <h2>Need more AI edits?</h2>
            <p className="muted small">Top up on any plan, including Free. Bought credits don't expire.</p>
          </div>
          <div className="pack-row">
            {packs.map((p) => (
              <button key={p.id} className="pack" disabled={!canBuy || !!busy} onClick={async () => {
                setBusy(p.id);
                try { await startTopup(p.id); } catch (e: any) { toast(e.message, "error"); setBusy(""); }
              }} title={canBuy ? `Charged as R${p.zar}` : "Coming soon"}>
                <b>{p.credits}</b><span>AI edits</span><em>{busy === p.id ? <span className="spinner" /> : canBuy ? `$${p.usd}` : "Soon"}</em>
              </button>
            ))}
          </div>
        </section>
      )}
      <div className="pricing-notes muted small">
        <p><b>What's an AI edit?</b> One request the AI plans for you, such as "make a 30-second highlight with music". It costs one credit, or two with Opus, our most capable model. Instant commands like "make it vertical", "add captions" or "undo", and the one-click styles, are free. Questions and failed edits never cost credits.</p>
        <p>Prices are in US dollars. Checkout is processed securely by PayFast and charged in South African rand at the equivalent amount (Creator R279 a month, Pro R549), so your bank may show a small conversion. We never see your card number. Cancel any time in Settings: your plan stays active until the end of the period you've paid for.</p>
      </div>
    </div>
  );
}
