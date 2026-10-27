import { useEffect, useState } from "react";
import { Link, useNavigate } from "react-router-dom";
import { useApp } from "../App";
import { Icon } from "./Icon";
import Modal from "./Modal";
import { LIMIT_EVENT } from "../limits";


const PERKS = ["AI editing included: no API key needed", "Up to 400 minutes of footage a month", "25 GB storage, originals kept 30 days"];

function useFree() {
  const { me } = useApp();
  return !!me && me.plan === "free";
}

export function SidebarUpsell() {
  const { me } = useApp();
  if (!useFree()) return null;
  return (
    <Link to="/pricing" className="upsell-card">
      <div className="row" style={{ gap: 8 }}><Icon name="sparkles" size={16} /><b>Go Creator</b><span className="chip tiny upsell-price">$12/mo</span></div>
      <div className="small">{me?.api_key.set ? "Bigger limits, longer clips and 30-day storage." : "Edit with AI without an API key. Bigger limits, longer clips."}</div>
      <span className="btn sm upsell-btn">See plans <Icon name="send" size={13} /></span>
    </Link>
  );
}

export function DashboardUpsell() {
  const free = useFree();
  const [hidden, setHidden] = useState(() => {
    try {
      return Number(localStorage.getItem("sekt-upsell-hidden") || 0) > Date.now();
    } catch {
      return false;
    }
  });
  if (!free || hidden) return null;
  const hide = () => {
    try {
      localStorage.setItem("sekt-upsell-hidden", String(Date.now() + 7 * 24 * 3600 * 1000));
    } catch { /* private mode */ }
    setHidden(true);
  };
  return (
    <section className="upsell-banner" aria-label="Upgrade">
      <div className="upsell-glow" aria-hidden="true" />
      <div className="grow">
        <span className="chip tiny upsell-price">New · Paid plans</span>
        <h2>Skip the API key. Just make videos.</h2>
        <p className="small">Creator includes AI editing, 400 minutes of footage a month and 25 GB of storage. From <b>$12/month</b>, cancel any time.</p>
        <ul className="upsell-perks">{PERKS.map((p) => <li key={p}><Icon name="check" size={14} /> {p}</li>)}</ul>
      </div>
      <div className="col upsell-actions">
        <Link className="btn primary lg" to="/pricing">See plans</Link>
        <button className="btn ghost sm" onClick={hide}>Not now</button>
      </div>
    </section>
  );
}

export function LimitUpsell() {
  const free = useFree();
  const nav = useNavigate();
  const [msg, setMsg] = useState<string | null>(null);
  useEffect(() => {
    const on = (e: Event) => setMsg((e as CustomEvent<string>).detail);
    window.addEventListener(LIMIT_EVENT, on);
    return () => window.removeEventListener(LIMIT_EVENT, on);
  }, []);
  if (!msg || !free) return null;
  return (
    <Modal onClose={() => setMsg(null)}>
      <div className="upsell-modal">
        <span className="chip tiny upsell-price">Free plan limit</span>
        <h2>You've hit a free-plan limit</h2>
        <p className="muted">{msg}</p>
        <p>Creator gives you room to keep going:</p>
        <ul className="upsell-perks">{PERKS.map((p) => <li key={p}><Icon name="check" size={14} /> {p}</li>)}</ul>
        <div className="row" style={{ justifyContent: "flex-end", marginTop: 16 }}>
          <button className="btn ghost" onClick={() => setMsg(null)}>Maybe later</button>
          <button className="btn primary" onClick={() => { setMsg(null); nav("/pricing"); }}>See plans · from $12/mo</button>
        </div>
      </div>
    </Modal>
  );
}
