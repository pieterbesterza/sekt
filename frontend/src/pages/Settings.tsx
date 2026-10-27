import { useEffect, useState } from "react";
import { api, downloadJson, fmtBytes } from "../api";
import { useApp, type Me } from "../App";
import { Icon } from "../components/Icon";
import Modal from "../components/Modal";
import BillingSection from "./BillingSection";
import { startTopup, type Pack } from "../billing";
import { logOut } from "../firebase";

type Usage = { spent_today: number; cap: number; days: { day: string; requests: number; cost_usd: number; input_tokens: number; output_tokens: number }[]; storage_bytes: number; storage_limit: number };

export default function Settings() {
  const { me, setMe, models, toast } = useApp();
  const [key, setKey] = useState("");
  const [busy, setBusy] = useState(false);
  const [usage, setUsage] = useState<Usage | null>(null);
  const [deleting, setDeleting] = useState(false);
  const [confirm, setConfirm] = useState("");

  useEffect(() => {
    api<Usage>("/api/usage").then(setUsage).catch(() => {});
  }, [me?.api_key.set]);
  if (!me) return null;

  const saveKey = async () => {
    setBusy(true);
    try {
      const r = await api<{ user: Me }>("/api/settings/api-key", { method: "PUT", body: { api_key: key.trim() } });
      setMe(r.user);
      setKey("");
      toast("Key saved and verified with Anthropic. AI editing is on.", "ok");
    } catch (e: any) {
      toast(e.message, "error");
    } finally {
      setBusy(false);
    }
  };
  const removeKey = async () => {
    const r = await api<{ user: Me }>("/api/settings/api-key", { method: "DELETE" });
    setMe(r.user);
    toast("Key removed. It has been deleted from SEKT.", "ok");
  };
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
  const model = models.find((m) => m.id === me.settings.model);

  return (
    <>
      <div className="topbar"><div className="grow"><h1>Settings</h1><div className="muted">Your plan, AI editing and data.</div></div></div>
      <div className="settings-grid">
        {me.byok_enabled ? (
          <section className="glass pad col" style={{ gap: 14 }}>
            <div className="row"><Icon name="cpu" /><h2 className="grow">AI editing</h2>
              {me.api_key.set ? <span className="chip green"><Icon name="check" size={12} /> On</span> : <span className="chip amber">Off: add a key</span>}</div>
            <p className="muted small">SEKT's AI editor runs on Anthropic's Claude using <b>your own API key</b>. Anthropic bills you directly. Your key is encrypted (AES-256) before it's stored, is never shown again, and is only used for your edits. Create one at <a href="https://console.anthropic.com/settings/keys" target="_blank" rel="noreferrer">console.anthropic.com</a> → API keys.</p>
            {me.api_key.set ? (
              <div className="row wrap">
                <span className="chip mono">sk-ant-…{me.api_key.last4}</span>
                <span className="tiny faint">added {me.api_key.added_at?.slice(0, 10)}</span>
                <div className="grow" />
                <button className="btn sm danger" onClick={removeKey}><Icon name="trash" size={14} /> Remove key</button>
              </div>
            ) : (
              <div className="row">
                <input className="input mono" type="password" autoComplete="off" spellCheck={false} placeholder="sk-ant-api03-…" value={key} onChange={(e) => setKey(e.target.value)} aria-label="Anthropic API key" />
                <button className="btn primary" onClick={saveKey} disabled={busy || key.trim().length < 20}>{busy ? <span className="spinner" /> : "Save & verify"}</button>
              </div>
            )}
            <div className="grid2">
              <label className="field"><span>Model</span>
                <select className="input" value={me.settings.model} onChange={(e) => patch({ model: e.target.value })}>
                  {models.map((m) => <option key={m.id} value={m.id}>{m.label}</option>)}
                </select>
                {model?.price_in != null && model.price_out != null && <span className="tiny faint">${model.price_in.toFixed(2)} / ${model.price_out.toFixed(2)} per million input / output tokens (Anthropic list price)</span>}
              </label>
              <label className="field"><span>Thinking effort</span>
                <select className="input" value={me.settings.effort} onChange={(e) => patch({ effort: e.target.value })}>
                  <option value="low">Low · fastest</option><option value="medium">Medium · recommended</option><option value="high">High · most careful</option>
                </select>
              </label>
            </div>
            <label className="field"><span>Daily spend cap (USD, estimated)</span>
              <div className="row">
                <input className="input" type="number" min={0.1} max={100} step={0.5} defaultValue={me.settings.daily_cap_usd}
                  onBlur={(e) => Number(e.target.value) !== me.settings.daily_cap_usd && patch({ daily_cap_usd: Number(e.target.value) })} style={{ maxWidth: 140 }} />
                {usage && <span className="small muted">Spent today: ${usage.spent_today.toFixed(3)} of ${usage.cap.toFixed(2)}</span>}
              </div>
            </label>
          </section>
        ) : (
          <section className="glass pad col" style={{ gap: 12 }}>
            <div className="row"><Icon name="wand" /><h2 className="grow">AI editing</h2>
              {me.credits ? <span className="chip violet"><b>{me.credits.total}</b>&nbsp;credits</span> : <span className="chip">Instant edits only</span>}</div>
            {me.credits ? (
              <>
                <p className="muted small">Describe the video you want and SEKT edits it. One credit per AI edit ({`two with Opus`}). Instant edits like “make it vertical” and styles are always free, and edits that fail don't cost anything.</p>
                <div className="credit-buckets">
                  {me.credits.allowance > 0 && <div><b>{me.credits.plan}</b><span>of {me.credits.allowance} this month</span></div>}
                  {me.credits.free > 0 && <div><b>{me.credits.free}</b><span>free credits</span></div>}
                  <div><b>{me.credits.topup}</b><span>bought credits</span></div>
                </div>
                <label className="field"><span>AI model</span>
                  <select className="input" value={me.settings.model} onChange={(e) => patch({ model: e.target.value })}>
                    {models.map((m) => <option key={m.id} value={m.id}>{m.label} · {m.credits} credit{m.credits === 1 ? "" : "s"} per edit</option>)}
                  </select>
                </label>
                <Packs canBuy={me.can_checkout} />
              </>
            ) : (
              <p className="muted small">Instant edits work on every plan: “make it vertical”, “add captions”, “make it 30 seconds”, “warmer”, “undo”. AI editing is coming soon.</p>
            )}
            {me.api_key.set && (
              <div className="row wrap">
                <span className="small muted">You saved an Anthropic key during the beta (<span className="mono">…{me.api_key.last4}</span>). It's no longer used.</span>
                <div className="grow" />
                <button className="btn sm danger" onClick={removeKey}><Icon name="trash" size={14} /> Delete saved key</button>
              </div>
            )}
          </section>
        )}

        {me.byok_enabled && (
        <section className="glass pad col" style={{ gap: 12 }}>
          <div className="row"><Icon name="clock" /><h2 className="grow">AI usage</h2></div>
          {!usage?.days.length ? <div className="small faint">No AI requests yet.</div> : (
            <table className="table">
              <thead><tr><th>Day</th><th>Requests</th><th>Tokens in / out</th><th>Est. cost</th></tr></thead>
              <tbody>{usage.days.map((d) => (
                <tr key={d.day}><td>{d.day}</td><td>{d.requests}</td><td>{d.input_tokens.toLocaleString()} / {d.output_tokens.toLocaleString()}</td><td>${d.cost_usd.toFixed(3)}</td></tr>
              ))}</tbody>
            </table>
          )}
          <p className="tiny faint">Estimates use Anthropic's list prices. Your Anthropic console shows what you're actually billed.</p>
        </section>)}

        <BillingSection />

        <section className="glass pad col" style={{ gap: 12 }}>
          <div className="row"><Icon name="database" /><h2 className="grow">Your data</h2></div>
          {usage && <div className="small muted">Storage used: {fmtBytes(usage.storage_bytes)} of {fmtBytes(usage.storage_limit)} (beta limit). Original uploads are deleted after 7 days; download your exports.</div>}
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
          <p className="muted">This permanently deletes your account, every project, upload, version and export, your usage history. It can't be undone. We keep only minimal records the law requires (for example copyright notices).</p>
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
