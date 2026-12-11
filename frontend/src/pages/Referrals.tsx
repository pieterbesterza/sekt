import { useCallback, useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { api } from "../api";
import { useApp } from "../App";
import { Icon } from "../components/Icon";
import Modal from "../components/Modal";
import { inviteLink } from "../referral";
import { useTitle } from "../title";

type FriendStatus = "joined" | "pending" | "available" | "paid" | "cancelled" | "not_counted";
type Payout = { id: string; amount_usd: number; method: string; destination: string; status: "requested" | "paid" | "rejected"; requested_at: string; paid_at?: string | null; reference?: string | null; note?: string | null };
export type Data = {
  code: string; reward: number; cash_reward_usd: number; hold_days: number; min_payout_usd: number; monthly_cap: number;
  joined: number; paying: number; pending_usd: number; available_usd: number; requested_usd: number; paid_usd: number;
  can_request: boolean; friends: { name: string; joined_at: string; status: FriendStatus; available_at?: string | null }[];
  payouts: Payout[]; open_payout: Payout | null; methods: { id: string; name: string }[];
};

const usd = (n: number) => `$${n.toFixed(n % 1 ? 2 : 0)}`;
const day = (iso?: string | null) => (iso ? new Date(iso).toLocaleDateString(undefined, { day: "numeric", month: "short", year: "numeric" }) : "");
const METHOD: Record<string, string> = { paypal: "PayPal", wise: "Wise" };

function StatusChip({ s, at }: { s: FriendStatus; at?: string | null }) {
  switch (s) {
    case "joined": return <span className="chip">Signed up</span>;
    case "pending": return <span className="chip" title="Subscribed. Your $5 is held for 30 days in case they get a refund.">Held until {at ? new Date(at).toLocaleDateString(undefined, { day: "numeric", month: "short" }) : ""}</span>;
    case "available": return <span className="chip green">Earned</span>;
    case "paid": return <span className="chip">Paid out</span>;
    case "cancelled": return <span className="chip red">Refunded</span>;
    default: return <span className="chip" title="Over the monthly limit, or they were already a customer">Not counted</span>;
  }
}

export default function ReferralsPage() {
  useTitle("Refer and earn");
  const { toast } = useApp();
  const [d, setD] = useState<Data | null>(null);
  const [asking, setAsking] = useState(false);
  const load = useCallback(() => api<Data>("/api/referrals").then(setD).catch((e) => toast(e.message, "error")), [toast]);
  useEffect(() => { load(); }, [load]);

  const link = d ? inviteLink(d.code) : "";
  const copy = async () => {
    try { await navigator.clipboard.writeText(link); toast("Invite link copied", "ok"); }
    catch { toast("Couldn't copy. Select the link and copy it.", "error"); }
  };
  const share = async () => {
    try { await navigator.share({ title: "SEKT", text: `Try SEKT, the AI video editor. You get ${d?.reward ?? 5} free AI edits when you sign up.`, url: link }); }
    catch { /* closed the share sheet */ }
  };

  const cash = d?.cash_reward_usd ?? 5;
  const min = d?.min_payout_usd ?? 20;
  const have = d?.available_usd ?? 0;
  const toGo = Math.max(0, Math.ceil((min - have) / cash));

  return (
    <>
      <div className="topbar"><div className="grow">
        <h1>Refer and earn</h1>
        <div className="muted">Get {usd(cash)} for every friend who subscribes to a paid plan. They get {d?.reward ?? 5} free AI edits.</div>
      </div><Link className="btn" to="/referrals/dashboard"><Icon name="chart" size={15} /> Dashboard</Link></div>

      <div className="col ref-page" style={{ gap: 16 }}>
        <section className="glass pad col" style={{ gap: 12 }}>
          <h2>Your invite link</h2>
          {d ? (
            <div className="invite-link">
              <input className="input" readOnly value={link} onFocus={(e) => e.currentTarget.select()} aria-label="Your invite link" />
              <button className="btn primary" onClick={copy}><Icon name="copy" size={15} /> Copy</button>
              {"share" in navigator && <button className="btn" onClick={share}><Icon name="share" size={15} /> Share</button>}
            </div>
          ) : <span className="spinner" />}
          <p className="small muted">Put it in your video descriptions, your bio or a message to a friend.</p>
        </section>

        <div className="stats ref-stats" style={{ marginBottom: 0 }}>
          <div className="stat"><div className="label">Friends joined</div><div className="value">{d?.joined ?? "–"}</div></div>
          <div className="stat"><div className="label">Subscribed</div><div className="value">{d?.paying ?? "–"}</div></div>
          <div className="stat"><div className="label">Pending</div><div className="value">{d ? usd(d.pending_usd) : "–"}</div>
            <div className="sub">held {d?.hold_days ?? 30} days after they pay</div></div>
          <div className="stat"><div className="label">Paid out</div><div className="value">{d ? usd(d.paid_usd) : "–"}</div></div>
        </div>

        <section className="glass pad col" style={{ gap: 12 }} aria-labelledby="ref-payout">
          <div className="row"><h2 id="ref-payout" className="grow">Payout</h2>
            {d && !d.open_payout && <button className="btn primary" disabled={!d.can_request} onClick={() => setAsking(true)}>{d.can_request ? `Request ${usd(have)}` : "Request payout"}</button>}
          </div>
          {!d ? <span className="spinner" /> : d.open_payout ? (
            <p className="small">
              <b>{usd(d.open_payout.amount_usd)}</b> requested on {day(d.open_payout.requested_at)}, to your {METHOD[d.open_payout.method] ?? d.open_payout.method} account {d.open_payout.destination}.
              <span className="muted"> We pay requests by hand, usually within 14 days, and email you when it's sent.</span>
            </p>
          ) : (
            <>
              <div className="row ref-progress-head">
                <span className="ref-amount"><b>{usd(have)}</b> <span className="muted">ready of the {usd(min)} minimum</span></span>
                <span className="grow" />
                {toGo > 0 && <span className="small muted">{toGo} more subscriber{toGo === 1 ? "" : "s"} to go</span>}
              </div>
              <div className="progress" role="progressbar" aria-valuemin={0} aria-valuemax={min} aria-valuenow={Math.min(have, min)} aria-label="Towards your first payout">
                <i style={{ width: `${Math.min(100, (have / min) * 100)}%` }} />
              </div>
              <p className="tiny faint">Paid by PayPal or Wise, in US dollars.</p>
            </>
          )}
        </section>

        <section className="glass pad col" style={{ gap: 10 }} aria-labelledby="ref-friends">
          <h2 id="ref-friends">Friends</h2>
          {!d ? <span className="spinner" /> : !d.friends.length ? (
            <p className="small muted">Nobody has joined with your link yet. Friends show up here as soon as they sign up.</p>
          ) : (
            <div className="table-wrap">
              <table className="table ref-table">
                <thead><tr><th>Friend</th><th className="ref-joined">Joined</th><th>Status</th></tr></thead>
                <tbody>{d.friends.map((f, i) => (
                  <tr key={i}><td>{f.name}</td><td className="nowrap ref-joined">{day(f.joined_at)}</td><td><StatusChip s={f.status} at={f.available_at} /></td></tr>
                ))}</tbody>
              </table>
            </div>
          )}
        </section>

        {!!d?.payouts.length && (
          <section className="glass pad col" style={{ gap: 10 }} aria-labelledby="ref-history">
            <h2 id="ref-history">Payout history</h2>
            <div className="table-wrap">
              <table className="table ref-table">
                <thead><tr><th>Requested</th><th>Amount</th><th>To</th><th>Status</th></tr></thead>
                <tbody>{d.payouts.map((p) => (
                  <tr key={p.id}>
                    <td className="nowrap">{day(p.requested_at)}</td><td>{usd(p.amount_usd)}</td>
                    <td className="ellipsis" style={{ maxWidth: 220 }}>{METHOD[p.method] ?? p.method} · {p.destination}</td>
                    <td>{p.status === "paid" ? <span className="chip green" title={p.reference ? `Reference ${p.reference}` : undefined}>Paid {day(p.paid_at)}</span>
                      : p.status === "rejected" ? <span className="chip red" title={p.note ?? undefined}>Not paid</span>
                      : <span className="chip">Requested</span>}</td>
                  </tr>
                ))}</tbody>
              </table>
            </div>
          </section>
        )}

        <section className="col ref-rules small muted" style={{ gap: 6 }}>
          <h3 className="small" style={{ color: "var(--text)" }}>How it works</h3>
          <p>A friend signs up with your link and gets {d?.reward ?? 5} free AI edits. When they first pay for Creator or Pro, you earn {usd(cash)}. Credit packs don't count, and each friend counts once.</p>
          <p>The {usd(cash)} is held for {d?.hold_days ?? 30} days in case the payment is refunded. After that it's ready to pay out. You can earn from up to {d?.monthly_cap ?? 20} friends a month.</p>
          <p>Once you have {usd(min)} ready, request a payout. <Link to="/legal/terms#referrals">Referral terms</Link></p>
        </section>
      </div>

      {asking && d && <PayoutModal d={d} onClose={() => setAsking(false)} onDone={() => { setAsking(false); load(); toast("Payout requested. We'll email you when it's sent.", "ok"); }} />}
    </>
  );
}

export function PayoutModal({ d, onClose, onDone }: { d: Data; onClose: () => void; onDone: () => void }) {
  const { me } = useApp();
  const [method, setMethod] = useState(d.methods[0]?.id ?? "paypal");
  const [dest, setDest] = useState(me?.email ?? "");
  const [name, setName] = useState("");
  const [country, setCountry] = useState("");
  const [agree, setAgree] = useState(false);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState("");
  const send = async (e: React.FormEvent) => {
    e.preventDefault();
    setBusy(true); setErr("");
    try {
      await api("/api/referrals/payouts", { body: { method, destination: dest.trim(), legal_name: name.trim(), country: country.trim(), accept_terms: agree } });
      onDone();
    } catch (x) {
      setErr((x as Error).message);
      setBusy(false);
    }
  };
  const label = METHOD[method] ?? method;
  return (
    <Modal onClose={onClose} label="Request a payout">
      <form className="col" style={{ gap: 14 }} onSubmit={send}>
        <div className="row"><h2 className="grow">Request {usd(d.available_usd)}</h2>
          <button type="button" className="btn sm icon ghost" onClick={onClose} aria-label="Close"><Icon name="x" size={16} /></button></div>
        <div className="field">Pay me by
          <div className="seg-toggle" role="radiogroup" aria-label="Payout method" style={{ alignSelf: "flex-start" }}>
            {d.methods.map((m) => <button key={m.id} type="button" role="radio" aria-checked={method === m.id} className={method === m.id ? "on" : ""} onClick={() => setMethod(m.id)}>{m.name}</button>)}
          </div>
        </div>
        <label className="field">{label} email
          <input className="input" type="email" required autoComplete="email" value={dest} onChange={(e) => setDest(e.target.value)} />
        </label>
        <div className="grid2 ref-grid">
          <label className="field">Full legal name
            <input className="input" required minLength={2} autoComplete="name" value={name} onChange={(e) => setName(e.target.value)} />
          </label>
          <label className="field">Country
            <input className="input" required minLength={2} autoComplete="country-name" value={country} onChange={(e) => setCountry(e.target.value)} />
          </label>
        </div>
        <label className="check"><input type="checkbox" checked={agree} onChange={(e) => setAgree(e.target.checked)} required />
          <span>I accept the <Link to="/legal/terms#referrals" target="_blank">referral terms</Link>, and I'm responsible for any tax on this income.</span></label>
        {err && <div className="small" role="alert" style={{ color: "var(--red)" }}>{err}</div>}
        <div className="row" style={{ justifyContent: "flex-end" }}>
          <button type="button" className="btn" onClick={onClose}>Cancel</button>
          <button className="btn primary" disabled={busy || !agree}>{busy && <span className="spinner" />} Request {usd(d.available_usd)}</button>
        </div>
        <p className="tiny faint">We check each request and pay it by hand, usually within 14 days. Check the email is right: money sent to the wrong account can't be got back.</p>
      </form>
    </Modal>
  );
}
