import { useEffect, useState } from "react";
import { api, downloadJson, fmtBytes } from "../api";
import { useApp, type Me } from "../App";
import { Icon } from "../components/Icon";
import Modal from "../components/Modal";
import BillingSection from "./BillingSection";
import { startTopup, type Pack } from "../billing";
import { logOut } from "../firebase";

type Usage = { storage_bytes: number; storage_limit: number };

const SIGNUP_NOTE: Record<string, string> = {
  disposable_email: "Free sign-up credits aren't available for temporary email addresses. Instant edits and styles still work, and you can buy credits or pick a plan.",
  inbox_already_used: "This email inbox already received free sign-up credits on another account. You can buy credits or pick a plan.",
  ip_limit: "Free sign-up credits are limited per network each day. Yours will be added on a later visit.",
  daily_limit: "Today's free sign-up credits have run out. Yours will be added on a later visit.",
};

export default function Settings() {
  const { me, setMe, models, toast } = useApp();
  const [usage, setUsage] = useState<Usage | null>(null);
  const [deleting, setDeleting] = useState(false);
  const [confirm, setConfirm] = useState("");

  useEffect(() => {
    api<Usage>("/api/usage").then(setUsage).catch(() => {});
  }, []);
  if (!me) return null;

  const patch = async (body: any) => {
    try {
      const r = await api<{ user: Me }>("/api/settings", { method: "PATCH", body });
      setMe(r.user);
      toast("Saved", "ok");
    } catch (e: any) {
      toast(e.message, "error");
    }
  };
  const del = async () => {
    try {
      await api("/api/account/delete", { body: { confirm } });
      await logOut();
      toast("Your account and all its data were deleted.", "ok");
    } catch (e: any) {
      toast(e.message, "error");
    }
  };

  return (
    <>
      <div className="topbar"><div className="grow"><h1>Settings</h1><div className="muted">Your plan, AI editing and data.</div></div></div>
      <div className="settings-grid">
        <section className="glass pad col" style={{ gap: 12 }}>
          <div className="row"><Icon name="wand" /><h2 className="grow">AI editing</h2>
            {me.credits ? <span className="chip violet"><b>{me.credits.total}</b>&nbsp;credits</span> : <span className="chip">Instant edits only</span>}</div>
          {me.credits ? (
            <>
              <p className="muted small">Describe the video you want and SEKT edits it. One credit per AI edit (two with Opus). Instant edits like “make it vertical” and styles are always free, and edits that fail don't cost anything.</p>
              <div className="credit-buckets">
                {me.credits.allowance > 0 && <div><b>{me.credits.plan}</b><span>of {me.credits.allowance} this month</span></div>}
                {me.credits.free > 0 && <div><b>{me.credits.free}</b><span>free credits</span></div>}
                <div><b>{me.credits.topup}</b><span>bought credits</span></div>
              </div>
              <label className="field"><span>AI model</span>
                <select className="input" value={me.settings.model} onChange={(e) => patch({ model: e.target.value })}>
                  {models.map((m) => <option key={m.id} value={m.id}>{m.label} · {m.credits} credit{m.credits === 1 ? "" : "s"} per edit</option>)}
                </select>
                <span className="tiny faint">Free sign-up credits always use Sonnet.</span>
              </label>
              {me.credits.signup && SIGNUP_NOTE[me.credits.signup] && <div className="hint-box small"><Icon name="alert" size={16} /><div>{SIGNUP_NOTE[me.credits.signup]}</div></div>}
              <Packs canBuy={me.can_checkout} />
            </>
          ) : (
            <p className="muted small">Instant edits work on every plan: “make it vertical”, “add captions”, “make it 30 seconds”, “warmer”, “undo”.</p>
          )}
        </section>

        <BillingSection />

        <section className="glass pad col" style={{ gap: 12 }}>
          <div className="row"><Icon name="database" /><h2 className="grow">Your data</h2></div>
          {usage && <div className="small muted">Storage used: {fmtBytes(usage.storage_bytes)} of {fmtBytes(usage.storage_limit)} (your plan's limit). Download your exports: original uploads are deleted after a while (7 days on Free, 30 on paid plans).</div>}
          <div className="row wrap">
            <button className="btn" onClick={() => downloadJson("/api/account/export", "sekt-my-data.json").catch((e) => toast(e.message, "error"))}><Icon name="download" size={15} /> Download my data</button>
            <button className="btn danger" onClick={() => setDeleting(true)}><Icon name="trash" size={15} /> Delete my account</button>
          </div>
          <div className="small muted">Signed in as <b>{me.email}</b>.</div>
        </section>
      </div>
      {deleting && (
        <Modal onClose={() => setDeleting(false)}>
          <h2>Delete your account?</h2>
          <p className="muted">This permanently deletes your account, every project, upload, version and export, and your credits. It can't be undone. We keep only minimal records the law requires (for example copyright notices).</p>
          <label className="field"><span>Type DELETE to confirm</span><input className="input" value={confirm} onChange={(e) => setConfirm(e.target.value)} autoFocus /></label>
          <div className="row" style={{ justifyContent: "flex-end", marginTop: 14 }}>
            <button className="btn ghost" onClick={() => setDeleting(false)}>Cancel</button>
            <button className="btn danger" disabled={confirm !== "DELETE"} onClick={del}>Delete everything</button>
          </div>
        </Modal>
      )}
    </>
  );
}

function Packs({ canBuy }: { canBuy: boolean }) {
  const { toast } = useApp();
  const [packs, setPacks] = useState<Pack[]>([]);
  const [busy, setBusy] = useState("");
  useEffect(() => {
    api<{ packs: Pack[] }>("/api/plans").then((r) => setPacks(r.packs)).catch(() => {});
    if (new URLSearchParams(window.location.search).get("billing") === "topup") toast("Payment received. Your credits appear as soon as PayFast confirms it.", "ok");
  }, [toast]);
  const buy = async (id: string) => {
    setBusy(id);
    try {
      await startTopup(id);
    } catch (e: any) {
      toast(e.message, "error");
      setBusy("");
    }
  };
  if (!packs.length) return null;
  return (
    <div className="col" style={{ gap: 8 }}>
      <div className="small" style={{ fontWeight: 650 }}>Need more? Credit packs</div>
      <div className="pack-row">
        {packs.map((p) => (
          <button key={p.id} className="pack" disabled={!canBuy || !!busy} onClick={() => buy(p.id)} title={canBuy ? `Charged as R${p.zar}` : "Coming soon"}>
            <b>{p.credits}</b><span>credits</span><em>{busy === p.id ? <span className="spinner" /> : `$${p.usd}`}</em>
          </button>
        ))}
      </div>
      <span className="tiny faint">{canBuy ? "Charged in rand through PayFast. Bought credits don't expire." : "Credit packs are coming soon."}</span>
    </div>
  );
}
