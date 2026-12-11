import { useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { api } from "../api";
import { useApp } from "../App";
import { Icon } from "../components/Icon";
import { startCheckout, usePlay, type Pack } from "../billing";
import { isApp } from "../native";
import { PackButtons } from "../wallet/Wallet";
import { useTitle } from "../title";

type Plan = {
  id: string; name: string; tagline: string; price_month: number; price_year: number; features: string[]; highlight: boolean;
};

export default function Pricing() {
  useTitle("Pricing");
  const { me, signedIn, toast, reloadMe } = useApp();
  const play = usePlay(() => reloadMe());
  const [plans, setPlans] = useState<Plan[]>([]);
  // billing is live: assume open until the API says otherwise, so a slow or failed load never shows "coming soon"
  const [billing, setBilling] = useState(true);
  const [yearly, setYearly] = useState(true);
  const [mode, setMode] = useState("sandbox");
  const [packs, setPacks] = useState<Pack[]>([]);
  const [busy, setBusy] = useState("");
  useEffect(() => {
    api<{ plans: Plan[]; billing_enabled: boolean; mode: string; packs: Pack[] }>("/api/plans")
      .then((r) => { setPlans(r.plans); setBilling(r.billing_enabled !== false); setMode(r.mode); setPacks(r.packs || []); })
      .catch(() => {});
  }, []);
  const current = me?.plan ?? "free";
  // website: admins and testers can try it before launch. The Android app sells through Google Play (Play's rules)
  const canBuy = isApp ? play.enabled : (billing || !!me?.can_checkout);
  const testing = !isApp && !billing && canBuy;
  const buy = async (plan: string) => {
    setBusy(plan);
    try {
      // website: off to Dodo's checkout page, then the wallet waits for the payment; a plan switch on an
      // existing subscription happens straight away. App: Google Play, returns when done
      const r = await startCheckout(plan, yearly ? "year" : "month");
      if (r === "paid") return; // going to the wallet
      await reloadMe();
      const name = plans.find((x) => x.id === plan)?.name ?? "your new plan";
      toast(r === "switched" ? `You're on ${name} now. You only paid the difference for this period.` : `You're on ${name}. Thank you!`, "ok");
    } catch (e: any) {
      if (!/cancel/i.test(e?.message || "")) toast(e.message, "error");
    } finally {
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
        {!(isApp ? play.enabled : billing) && <div className="chip amber"><Icon name="clock" size={13} /> Paid plans are coming soon. Prices may change before launch.</div>}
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
          const playPrice = play.prices[`${p.id}:${yearly ? "yearly" : "monthly"}`]; // Google Play's, in local currency
          return (
            <section key={p.id} className={`glass plan-card ${p.highlight ? "highlight" : ""}`} aria-label={`${p.name} plan`}>
              {p.highlight && <span className="chip violet tiny plan-badge">Most popular</span>}
              <h2>{p.name}</h2>
              <p className="muted small">{p.tagline}</p>
              <div className="plan-price">
                <span className="amount">{playPrice && !free ? playPrice : `$${Number.isInteger(perMonth) ? perMonth : perMonth.toFixed(2)}`}</span>
                <span className="muted small">{free ? "forever" : playPrice && yearly ? "/ year" : "/ month"}</span>
              </div>
              <div className="tiny faint plan-billed">{free ? "No card needed" : playPrice ? "Through Google Play · cancel any time"
                : yearly ? `$${p.price_year} billed yearly` : "Billed monthly · cancel any time"}</div>
              {isCurrent ? <button className="btn" disabled>Your plan</button>
                : free ? (signedIn ? <button className="btn" disabled>Included</button> : <Link className="btn" to="/signup">Start free</Link>)
                : !signedIn ? <Link className={`btn ${p.highlight ? "primary" : ""}`} to="/signup">Get {p.name}</Link>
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
          <PackButtons packs={packs} canBuy={canBuy} label="AI edits" prices={play.prices} onBought={() => reloadMe()} />
        </section>
      )}
      <div className="pricing-notes muted small">
        <p><b>What's an AI edit?</b> One request the AI plans for you, such as "make a 30-second highlight with music". It costs one credit, or two with Opus, our most capable model. Instant commands like "make it vertical", "add captions" or "undo", and the one-click styles, are free. Questions and failed edits never cost credits.</p>
        {isApp ? <p>Purchases go through Google Play and use your Google account's payment method. Manage or cancel a plan any time in Google Play (Payments and subscriptions) or in Settings here: your plan stays active until the end of the period you've paid for.</p> : <p>Prices are in US dollars. Sales tax or VAT is added at checkout where your country charges it. Payments are handled by Dodo Payments, the merchant of record for all our orders, so the charge on your statement comes from Dodo Payments. We never see your card number. Switching plans takes effect straight away and you only pay the difference. Cancel any time in Settings: your plan stays active until the end of the period you've paid for. Not happy? Get a full refund within 14 days if you've used no more than 10% of the payment's AI credits (<Link to="/legal/refunds">Refund Policy</Link>).</p>}
      </div>
    </div>
  );
}
