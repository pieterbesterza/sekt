import { useCallback, useEffect, useState } from "react";
import { api, timeAgo } from "../api";
import { useApp } from "../App";

type Overview = { takedowns: any[]; reports: any[]; support: any[]; users: any[]; audit: any[]; ai?: { free_grants_today: number; free_grants_cap: number; free_spend_today: number; free_budget: number; paid_spend_today: number; paid_budget: number; paid_key_separate: boolean };
  billing_attention?: { cancel_pending: any[]; refunds_due: any[] } };

export default function Admin() {
  const { toast } = useApp();
  const [d, setD] = useState<Overview | null>(null);
  const [tab, setTab] = useState<"support" | "takedowns" | "reports" | "users" | "audit">("support");
  const load = useCallback(() => api<Overview>("/api/admin/overview").then(setD).catch((e) => toast(e.message, "error")), [toast]);
  useEffect(() => { load(); }, [load]);

  const act = async (kind: string, ref: string, status: string, extra: any = {}) => {
    const note = window.prompt("Note for the record (optional)") ?? "";
    await api(`/api/admin/${kind}/${ref}`, { body: { status, note, ...extra } });
    toast("Updated", "ok");
    load();
  };
  const suspend = async (uid: string, suspended: boolean) => {
    await api(`/api/admin/users/${uid}/suspend`, { body: { suspended } });
    load();
  };

  return (
    <>
      <div className="topbar"><div className="grow"><h1>Admin</h1><div className="muted">Takedowns, abuse reports, users and the audit log.</div></div></div>
      {d?.billing_attention && (d.billing_attention.cancel_pending.length > 0 || d.billing_attention.refunds_due.length > 0) && (
        <div className="err" style={{ marginBottom: 16 }}>
          <b>Billing needs attention.</b>
          {d.billing_attention.cancel_pending.map((s) => <div key={s.id} className="small">Cancellation not yet confirmed by PayFast: user {s.uid}, {s.plan}, requested {s.cancel_requested_at?.slice(0, 16)} ({s.cancel_attempts} tries). Cancel it in the PayFast dashboard if this persists.</div>)}
          {d.billing_attention.refunds_due.map((p) => <div key={p.id} className="small">Refund due: PayFast payment {p.id}, R{p.amount_gross}, user {p.uid}, {p.created_at?.slice(0, 10)}: charged after the customer cancelled. Refund it in the PayFast dashboard.</div>)}
        </div>
      )}
      {d?.ai && (
        <div className="stats" style={{ marginBottom: 16 }}>
          <div className="glass stat"><div className="label">Free credit grants today</div><div className="value">{d.ai.free_grants_today}</div><div className="sub">cap {d.ai.free_grants_cap} a day · 2 per IP</div></div>
          <div className="glass stat"><div className="label">Free pool AI spend today</div><div className="value">${d.ai.free_spend_today.toFixed(2)}</div><div className="sub">pauses at ${d.ai.free_budget.toFixed(2)}</div></div>
          <div className="glass stat"><div className="label">Paid pool AI spend today</div><div className="value">${d.ai.paid_spend_today.toFixed(2)}</div><div className="sub">pauses at ${d.ai.paid_budget.toFixed(2)}</div></div>
          <div className="glass stat"><div className="label">Paid pool key</div><div className="value" style={{ fontSize: 20 }}>{d.ai.paid_key_separate ? "Separate" : "Shared"}</div><div className="sub">{d.ai.paid_key_separate ? "own Anthropic key" : "uses the free key"}</div></div>
        </div>
      )}
      <div className="seg-toggle" style={{ marginBottom: 14 }}>
        {(["support", "takedowns", "reports", "users", "audit"] as const).map((t) => (
          <button key={t} className={tab === t ? "on" : ""} onClick={() => setTab(t)}>{t} {d ? `(${(d as any)[t].length})` : ""}</button>
        ))}
      </div>
      <div className="glass pad">
        {!d ? <span className="spinner" /> : tab === "users" ? (
          <table className="table"><thead><tr><th>Email</th><th>Joined</th><th>Verified</th><th>Plan</th><th>Strikes</th><th></th></tr></thead>
            <tbody>{d.users.map((u) => (
              <tr key={u.id}><td>{u.email}</td><td>{timeAgo(u.created_at)}</td><td>{u.email_verified ? "yes" : "no"}</td><td>{u.plan}</td><td>{u.strikes || 0}</td>
                <td><button className="btn sm" onClick={() => suspend(u.id, !u.suspended)}>{u.suspended ? "Unsuspend" : "Suspend"}</button></td></tr>
            ))}</tbody></table>
        ) : tab === "audit" ? (
          <table className="table"><thead><tr><th>When</th><th>User</th><th>Action</th><th>IP</th></tr></thead>
            <tbody>{d.audit.map((a) => <tr key={a.id}><td>{timeAgo(a.created_at)}</td><td className="mono tiny">{a.uid.slice(0, 10)}</td><td>{a.action}</td><td className="tiny">{a.ip}</td></tr>)}</tbody></table>
        ) : (
          <div className="col">
            {(d as any)[tab].length === 0 && <div className="small faint">Nothing here.</div>}
            {(d as any)[tab].map((c: any) => (
              <div key={c.id} className="case">
                <div className="row wrap"><b>#{c.id}</b><span className={`chip ${c.priority === "urgent" ? "red" : ""}`}>{c.kind || c.reason || c.capacity}</span><span className="chip">{c.status}</span><span className="grow" /><span className="tiny faint">{timeAgo(c.created_at)}</span></div>
                <pre className="case-body">{JSON.stringify(Object.fromEntries(Object.entries(c).filter(([k]) => !["id", "notes"].includes(k))), null, 2)}</pre>
                <div className="row wrap">
                  <button className="btn sm" onClick={() => act(tab, c.id, "reviewing")}>Reviewing</button>
                  <button className="btn sm" onClick={() => { const pid = window.prompt("Project ID to remove"); if (pid) act(tab, c.id, "actioned", { remove_project_id: pid }); }}>Remove project</button>
                  <button className="btn sm" onClick={() => { const uid = window.prompt("User ID to give a strike"); if (uid) act(tab, c.id, "actioned", { strike_uid: uid }); }}>Strike user</button>
                  <button className="btn sm ghost" onClick={() => act(tab, c.id, "rejected")}>Reject</button>
                  <button className="btn sm ghost" onClick={() => act(tab, c.id, "closed")}>Close</button>
                </div>
              </div>
            ))}
          </div>
        )}
      </div>
    </>
  );
}
