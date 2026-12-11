import { useCallback, useEffect, useState } from "react";
import { abs, api, timeAgo } from "../api";
import { useApp } from "../App";

type Overview = { takedowns: any[]; reports: any[]; support: any[]; users: any[]; audit: any[]; creators: any[]; ai?: { free_grants_today: number; free_grants_cap: number; free_spend_today: number; free_budget: number; paid_spend_today: number; paid_budget: number; paid_key_separate: boolean };
  billing_attention?: { cancel_pending: any[]; refunds_due: any[] } };

// The creators tab groups applications so the live queue isn't buried under finished or rejected ones.
type CreatorFilter = "open" | "completed" | "rejected" | "deleted" | "all";
const CREATOR_GROUPS: { key: CreatorFilter; label: string; match: (s: string) => boolean }[] = [
  { key: "open", label: "Open", match: (s) => s === "pending" || s === "approved" || s === "posted" },
  { key: "completed", label: "Completed", match: (s) => s === "completed" },
  { key: "rejected", label: "Rejected", match: (s) => s === "rejected" },
  { key: "deleted", label: "Deleted", match: (s) => s === "deleted" },
  { key: "all", label: "All", match: () => true },
];
const creatorChip = (s: string) => s === "completed" ? "green" : s === "pending" || s === "posted" ? "amber"
  : s === "approved" ? "accent" : s === "rejected" ? "red" : "cyan";

type Metrics = {
  days: number; live: boolean; zar_per_usd: number;
  signups: { total: number; in_period: number; verified_in_period: number; by_day: { day: string; n: number }[] };
  conversion: { paying_now: number; ever_paid: number; rate_all: number; cohort: number; cohort_paid: number; rate_cohort: number };
  money: { revenue_usd: number; subs_usd: number; packs_usd: number; card_payments: number; play_payments: number;
    ai_cost_usd: number; ai_cost_paying_usd: number; ai_cost_free_usd: number; free_ai_users: number; free_users: number;
    ai_cost_per_free_ai_user_usd: number; cost_by_day: { day: string; usd: number }[] };
  recurring: { paying_now: number; test_plans: number; monthly: number; yearly: number; list_priced: number; mrr_usd: number;
    per_user_in_usd: number; per_user_ai_usd: number; per_user_left_usd: number };
  top_users: { uid: string; email: string | null; paying: boolean; ai_cost_usd: number; revenue_usd: number }[];
  refunds_owed: { count: number; total_usd: number };
};

const pct = (x: number) => `${(x * 100).toFixed(x > 0 && x < 0.1 ? 1 : 0)}%`;
const usd = (x: number) => `${x < 0 ? "-" : ""}$${Math.abs(x) < 10 ? Math.abs(x).toFixed(2) : Math.round(Math.abs(x)).toLocaleString()}`;
const plural = (n: number, one: string, many = one + "s") => `${n.toLocaleString()} ${n === 1 ? one : many}`;

/** Thin daily bars: enough to see a trend, no chart library. */
function Bars({ values, label }: { values: { day: string; v: number }[]; label: string }) {
  const max = Math.max(...values.map((x) => x.v), 0);
  return (
    <div className="admin-bars" role="img" aria-label={label}>
      {values.map((x) => (
        <span key={x.day} title={`${x.day}: ${x.v}`} style={{ height: `${max ? Math.max(6, (x.v / max) * 100) : 6}%` }} className={x.v ? "" : "zero"} />
      ))}
    </div>
  );
}

// Support tickets: filter by status and category, move a ticket to another category, mark it in progress or
// waiting, and closing archives it (the Archive view can reopen it).
const TICKET_KINDS = [
  { id: "support", label: "Help" }, { id: "suggestion", label: "Suggestion" }, { id: "bug", label: "Bug" }, { id: "billing", label: "Billing" },
];
const TICKET_STATUS: Record<string, { label: string; chip: string }> = {
  received: { label: "New", chip: "amber" }, in_progress: { label: "In progress", chip: "accent" },
  waiting: { label: "Waiting on user", chip: "cyan" }, closed: { label: "Closed", chip: "green" },
  reviewing: { label: "In progress", chip: "accent" }, actioned: { label: "Closed", chip: "green" }, rejected: { label: "Closed", chip: "green" },
};
type TicketView = "open" | "received" | "in_progress" | "waiting" | "archive";
const isArchived = (t: any) => !!t.archived_at || ["closed", "rejected", "actioned"].includes(t.status);
const ticketStatus = (t: any) => (t.status === "reviewing" ? "in_progress" : t.status);
const TICKET_VIEWS: { key: TicketView; label: string; match: (t: any) => boolean }[] = [
  { key: "open", label: "All open", match: (t) => !isArchived(t) },
  { key: "received", label: "New", match: (t) => !isArchived(t) && ticketStatus(t) === "received" },
  { key: "in_progress", label: "In progress", match: (t) => !isArchived(t) && ticketStatus(t) === "in_progress" },
  { key: "waiting", label: "Waiting on user", match: (t) => !isArchived(t) && ticketStatus(t) === "waiting" },
  { key: "archive", label: "Archive", match: isArchived },
];

function SupportTickets({ tickets, reload }: { tickets: any[]; reload: () => void }) {
  const { toast } = useApp();
  const [view, setView] = useState<TicketView>("open");
  const [kind, setKind] = useState<string>("all");
  const [sort, setSort] = useState<"newest" | "oldest" | "category">("newest");
  const [busy, setBusy] = useState<string | null>(null);
  const triage = async (ref: string, body: { status?: string; kind?: string; note?: string }, done = "Updated") => {
    setBusy(ref);
    try {
      await api(`/api/admin/support/${ref}/triage`, { body });
      toast(done, "ok");
      reload();
    } catch (e: any) { toast(e.message, "error"); }
    setBusy(null);
  };
  const close = (ref: string) => {
    const note = window.prompt("Closing note for the record (optional)");
    if (note === null) return;
    triage(ref, { status: "closed", note }, "Closed and archived");
  };
  const addNote = (ref: string) => {
    const note = window.prompt("Add a note");
    if (note?.trim()) triage(ref, { note }, "Note added");
  };
  const inView = tickets.filter(TICKET_VIEWS.find((v) => v.key === view)!.match);
  const kindOrder = (k: string) => { const i = TICKET_KINDS.findIndex((x) => x.id === k); return i < 0 ? 99 : i; };
  const shown = inView.filter((t) => kind === "all" || t.kind === kind).sort((a, b) =>
    sort === "category" ? kindOrder(a.kind) - kindOrder(b.kind) || (b.created_at || "").localeCompare(a.created_at || "")
      : sort === "oldest" ? (a.created_at || "").localeCompare(b.created_at || "") : (b.created_at || "").localeCompare(a.created_at || ""));
  return (
    <div className="col">
      <div className="seg-toggle" style={{ flexWrap: "wrap" }}>
        {TICKET_VIEWS.map((v) => (
          <button key={v.key} className={view === v.key ? "on" : ""} onClick={() => setView(v.key)}>{v.label} ({tickets.filter(v.match).length})</button>
        ))}
      </div>
      <div className="row wrap" style={{ gap: 8 }}>
        <div className="seg-toggle" style={{ flexWrap: "wrap" }}>
          <button className={kind === "all" ? "on" : ""} onClick={() => setKind("all")}>All ({inView.length})</button>
          {TICKET_KINDS.map((k) => (
            <button key={k.id} className={kind === k.id ? "on" : ""} onClick={() => setKind(k.id)}>{k.label} ({inView.filter((t) => t.kind === k.id).length})</button>
          ))}
        </div>
        <span className="grow" />
        <label className="row small muted" style={{ gap: 6 }}>Sort
          <select className="input sm" value={sort} onChange={(e) => setSort(e.target.value as any)} aria-label="Sort tickets">
            <option value="newest">Newest first</option><option value="oldest">Oldest first</option><option value="category">By category</option>
          </select>
        </label>
      </div>
      {shown.length === 0 && <div className="small faint">{view === "archive" ? "Nothing archived yet." : "No tickets here."}</div>}
      {shown.map((c) => {
        const st = TICKET_STATUS[ticketStatus(c)] || { label: c.status, chip: "" };
        const archived = isArchived(c);
        const off = busy === c.id;
        return (
          <div key={c.id} className="case">
            <div className="row wrap">
              <b>#{c.id}</b>
              <select className="input sm" style={{ width: "auto" }} value={c.kind} disabled={off} aria-label={`Category for ticket ${c.id}`}
                onChange={(e) => triage(c.id, { kind: e.target.value }, "Category changed")}>
                {TICKET_KINDS.map((k) => <option key={k.id} value={k.id}>{k.label}</option>)}
              </select>
              <span className={`chip ${st.chip}`}>{st.label}</span>
              <span className="grow" />
              <span className="tiny faint">{timeAgo(c.created_at)}{archived && c.archived_at ? ` · archived ${timeAgo(c.archived_at)}` : ""}</span>
            </div>
            <pre className="case-body">{JSON.stringify(Object.fromEntries(Object.entries(c).filter(([k]) => !["id", "notes", "archived_at", "archived_by", "updated_at"].includes(k))), null, 2)}</pre>
            {(c.notes || []).length > 0 && (
              <div className="col" style={{ gap: 4 }}>
                {c.notes.map((n: any, i: number) => (
                  <div key={i} className="small"><span className="tiny faint">{timeAgo(n.at)} · {n.by}</span> {n.text}</div>
                ))}
              </div>
            )}
            <div className="row wrap">
              {archived ? (
                <button className="btn sm" disabled={off} onClick={() => triage(c.id, { status: "received" }, "Reopened")}>Reopen</button>
              ) : (
                <>
                  {ticketStatus(c) !== "received" && <button className="btn sm" disabled={off} onClick={() => triage(c.id, { status: "received" })}>Mark new</button>}
                  {ticketStatus(c) !== "in_progress" && <button className="btn sm" disabled={off} onClick={() => triage(c.id, { status: "in_progress" })}>In progress</button>}
                  {ticketStatus(c) !== "waiting" && <button className="btn sm" disabled={off} onClick={() => triage(c.id, { status: "waiting" })}>Waiting on user</button>}
                  <button className="btn sm primary" disabled={off} onClick={() => close(c.id)}>Close &amp; archive</button>
                </>
              )}
              <button className="btn sm ghost" disabled={off} onClick={() => addNote(c.id)}>Add note</button>
            </div>
          </div>
        );
      })}
    </div>
  );
}

export default function Admin() {
  const { toast } = useApp();
  const [d, setD] = useState<Overview | null>(null);
  const [tab, setTab] = useState<"support" | "creators" | "takedowns" | "reports" | "users" | "audit">("support");
  const [creatorFilter, setCreatorFilter] = useState<CreatorFilter>("open");
  const [m, setM] = useState<Metrics | null>(null);
  const [days, setDays] = useState(30);
  const load = useCallback(() => api<Overview>("/api/admin/overview").then(setD).catch((e) => toast(e.message, "error")), [toast]);
  useEffect(() => { api<Metrics>(`/api/admin/metrics?days=${days}`).then(setM).catch(() => setM(null)); }, [days, d]);
  useEffect(() => { load(); }, [load]);

  const act = async (kind: string, ref: string, status: string, extra: any = {}) => {
    const note = window.prompt("Note for the record (optional)") ?? "";
    await api(`/api/admin/${kind}/${ref}`, { body: { status, note, ...extra } });
    toast("Updated", "ok");
    load();
  };
  const markRefunded = async (pid: string) => {
    if (!window.confirm(`Mark Dodo payment ${pid} as refunded? Do this once the refund shows in the Dodo dashboard.`)) return;
    const note = window.prompt("Note for the record (optional)") ?? "";
    try {
      await api(`/api/admin/payments/${pid}/refunded`, { body: { note } });
      toast("Marked refunded", "ok");
    } catch (e: any) { toast(e.message, "error"); }
    load();
  };
  const suspend = async (uid: string, suspended: boolean) => {
    await api(`/api/admin/users/${uid}/suspend`, { body: { suspended } });
    load();
  };
  // creator program: approving grants the starter credits, "Video checked" grants the rest (amounts editable)
  const review = async (uid: string, action: "approve" | "complete" | "reject", suggested = 0) => {
    let credits = 0;
    if (action !== "reject") {
      const v = window.prompt(action === "approve" ? "AI edits to give now (to make the video)" : "AI edits to give now that the video is live", String(suggested));
      if (v === null) return;
      credits = Math.max(0, Math.round(Number(v) || 0));
    }
    const note = window.prompt("Note for the record (optional)") ?? "";
    try {
      await api(`/api/admin/creators/${uid}/review`, { body: { action, credits, note } });
      toast(action === "reject" ? "Rejected" : `Gave ${credits} AI edits`, "ok");
    } catch (e: any) { toast(e.message, "error"); }
    load();
  };
  // soft delete clears an application out of the queue (reversible); restore puts it back where it was
  const moderate = async (uid: string, action: "delete" | "restore") => {
    if (action === "delete" && !window.confirm("Move this creator to the Deleted list? You can restore it later.")) return;
    try {
      await api(`/api/admin/creators/${uid}/review`, { body: { action, credits: 0, note: "" } });
      toast(action === "delete" ? "Moved to Deleted" : "Restored", "ok");
    } catch (e: any) { toast(e.message, "error"); }
    load();
  };

  return (
    <>
      <div className="topbar"><div className="grow"><h1>Admin</h1><div className="muted">Takedowns, abuse reports, users and the audit log.</div></div></div>
      {d?.billing_attention && (d.billing_attention.cancel_pending.length > 0 || d.billing_attention.refunds_due.length > 0) && (
        <div className="err" style={{ marginBottom: 16 }}>
          <b>Billing needs attention.</b>
          {d.billing_attention.cancel_pending.map((s) => <div key={s.id} className="small">Cancellation not yet confirmed by Dodo: user {s.uid}, {s.plan}, requested {s.cancel_requested_at?.slice(0, 16)} ({s.cancel_attempts} tries). Cancel it in the Dodo dashboard if this persists.</div>)}
          {d.billing_attention.refunds_due.map((p) => (
            <div key={p.id} className="row wrap small" style={{ marginTop: 6 }}>
              <span className="grow">Refund due: Dodo payment {p.id}, ${p.amount_gross}, {p.email || p.uid}, {p.created_at?.slice(0, 10)}. Charged after the customer cancelled. {p.refund_requested ? "SEKT asked Dodo to refund it; check it went through" : "Refund it in the Dodo dashboard"}, then mark it here.</span>
              <button className="btn sm" onClick={() => markRefunded(p.id)}>Mark refunded</button>
            </div>
          ))}
        </div>
      )}
      {m && (
        <section className="glass pad" style={{ marginBottom: 16 }} aria-label="Business metrics">
          <div className="row wrap" style={{ marginBottom: 12 }}>
            <h2 className="grow" style={{ margin: 0, fontSize: 18 }}>Growth and money</h2>
            <div className="seg-toggle">
              {[7, 30, 90].map((n) => <button key={n} className={days === n ? "on" : ""} onClick={() => setDays(n)}>{n} days</button>)}
            </div>
          </div>
          <div className="small faint" style={{ marginBottom: 10 }}>
            Money is in US dollars (old rand test payments at R{m.zar_per_usd} to $1). Cash is what reaches us after Dodo's fee and sales tax, for the last {m.days} days.{!m.live && " This site takes sandbox payments, so test payments are included."}
          </div>
          <div className="metric-grid">
            <div className="glass stat"><div className="label">Sign-ups, last {m.days} days</div><div className="value">{m.signups.in_period.toLocaleString()}</div>
              <div className="sub">{m.signups.verified_in_period} verified their email · {m.signups.total.toLocaleString()} all time</div>
              <Bars label={`Sign-ups per day over ${m.days} days`} values={m.signups.by_day.map((x) => ({ day: x.day, v: x.n }))} /></div>
            <div className="glass stat"><div className="label">Free to paid</div><div className="value">{pct(m.conversion.rate_cohort)}</div>
              <div className="sub">{m.conversion.cohort_paid} of the {plural(m.conversion.cohort, "person", "people")} who joined in the last {m.days} days have subscribed</div>
              <div className="sub">all time: {m.conversion.ever_paid} of {m.signups.total.toLocaleString()} ({pct(m.conversion.rate_all)})</div></div>
            <div className="glass stat"><div className="label">Paying users now</div><div className="value">{m.recurring.paying_now.toLocaleString()}</div>
              <div className="sub">{m.recurring.monthly} monthly · {m.recurring.yearly} yearly</div>
              <div className="sub">subscriptions worth {usd(m.recurring.mrr_usd)} a month, before fees</div>
              {m.recurring.test_plans > 0 && <div className="sub">not counted: {plural(m.recurring.test_plans, "account")} on a plan from a sandbox test</div>}</div>
            <div className="glass stat"><div className="label">Each paying user, a month</div><div className="value" style={m.recurring.per_user_left_usd < 0 ? { color: "var(--red)" } : undefined}>{usd(m.recurring.per_user_left_usd)} left</div>
              {m.recurring.paying_now ? <>
                <div className="sub">pays {usd(m.recurring.per_user_in_usd)} (yearly plans counted as 1/12)</div>
                <div className="sub">uses {usd(m.recurring.per_user_ai_usd)} of AI (last {m.days} days, scaled to a month)</div>
              </> : <div className="sub">no one is on a paid plan yet</div>}
              {m.recurring.list_priced > 0 && <div className="sub">{plural(m.recurring.list_priced, "subscription")} valued at list price (Google Play doesn't report amounts)</div>}</div>
            <div className="glass stat"><div className="label">Cash in, last {m.days} days</div><div className="value">{usd(m.money.revenue_usd)}</div>
              <div className="sub">from {plural(m.money.card_payments, "card payment")}{m.money.play_payments ? ` and ${plural(m.money.play_payments, "Google Play payment")}` : ""}</div>
              <div className="sub">{usd(m.money.subs_usd)} subscriptions · {usd(m.money.packs_usd)} AI edit packs</div>
              {m.money.play_payments > 0 && <div className="sub">plus {plural(m.money.play_payments, "Google Play payment")}, not included (see Play Console)</div>}</div>
            <div className="glass stat"><div className="label">AI cost, last {m.days} days</div><div className="value">{usd(m.money.ai_cost_usd)}</div>
              <div className="sub">{usd(m.money.ai_cost_paying_usd)} paying users · {usd(m.money.ai_cost_free_usd)} free users</div>
              <div className="sub">{m.money.free_ai_users} of {m.money.free_users.toLocaleString()} free users used AI, {usd(m.money.ai_cost_per_free_ai_user_usd)} each on average</div>
              <Bars label={`AI cost per day over ${m.days} days`} values={m.money.cost_by_day.map((x) => ({ day: x.day, v: x.usd }))} /></div>
            <div className="glass stat"><div className="label">Refunds owed</div><div className="value" style={m.refunds_owed.count ? { color: "var(--red)" } : undefined}>{m.refunds_owed.count}</div>
              <div className="sub">{m.refunds_owed.count ? `${usd(m.refunds_owed.total_usd)} to pay back` : "nothing owed"}</div></div>
          </div>
          {m.top_users.length > 0 && (
            <details style={{ marginTop: 12 }}>
              <summary className="small">Biggest AI users, last {m.days} days: what they cost against what they paid</summary>
              <div style={{ overflowX: "auto" }}>
                <table className="table" style={{ marginTop: 8 }}><thead><tr><th>User</th><th>Plan now</th><th>AI cost</th><th>Paid us (after fees)</th><th>Paid minus AI</th></tr></thead>
                  <tbody>{m.top_users.map((u) => {
                    const margin = u.revenue_usd - u.ai_cost_usd;
                    return <tr key={u.uid}><td>{u.email || u.uid}</td><td>{u.paying ? "paid" : "free"}</td><td>{usd(u.ai_cost_usd)}</td><td>{usd(u.revenue_usd)}</td>
                      <td style={margin < 0 ? { color: "var(--red)" } : undefined}>{usd(margin)}</td></tr>;
                  })}</tbody></table>
              </div>
            </details>
          )}
        </section>
      )}
      {d?.ai && (
        <div className="stats" style={{ marginBottom: 16 }}>
          <div className="glass stat"><div className="label">Free credit grants today</div><div className="value">{d.ai.free_grants_today}</div><div className="sub">cap {d.ai.free_grants_cap} a day · 2 per IP</div></div>
          <div className="glass stat"><div className="label">Free pool AI spend today</div><div className="value">${d.ai.free_spend_today.toFixed(2)}</div><div className="sub">pauses at ${d.ai.free_budget.toFixed(2)}</div></div>
          <div className="glass stat"><div className="label">Paid pool AI spend today</div><div className="value">${d.ai.paid_spend_today.toFixed(2)}</div><div className="sub">pauses at ${d.ai.paid_budget.toFixed(2)}</div></div>
          <div className="glass stat"><div className="label">Paid pool key</div><div className="value" style={{ fontSize: 20 }}>{d.ai.paid_key_separate ? "Separate" : "Shared"}</div><div className="sub">{d.ai.paid_key_separate ? "own Anthropic key" : "uses the free key"}</div></div>
        </div>
      )}
      <Showcase />
      <Payouts />
      <div className="seg-toggle" style={{ marginBottom: 14 }}>
        {(["support", "creators", "takedowns", "reports", "users", "audit"] as const).map((t) => (
          <button key={t} className={tab === t ? "on" : ""} onClick={() => setTab(t)}>{t} {d ? `(${t === "support" ? d.support.filter((x) => !isArchived(x)).length : (d as any)[t].length})` : ""}</button>
        ))}
      </div>
      <div className="glass pad">
        {!d ? <span className="spinner" /> : tab === "support" ? (
          <SupportTickets tickets={d.support} reload={load} />
        ) : tab === "creators" ? (
          <div className="col">
            <div className="seg-toggle" style={{ marginBottom: 6, flexWrap: "wrap" }}>
              {CREATOR_GROUPS.map((g) => (
                <button key={g.key} className={creatorFilter === g.key ? "on" : ""} onClick={() => setCreatorFilter(g.key)}>
                  {g.label} ({d.creators.filter((c) => g.match(c.status)).length})
                </button>
              ))}
            </div>
            {d.creators.length === 0 ? (
              <div className="small faint">No applications yet. The program page is /creators.</div>
            ) : d.creators.filter((c) => CREATOR_GROUPS.find((g) => g.key === creatorFilter)!.match(c.status)).length === 0 ? (
              <div className="small faint">No {CREATOR_GROUPS.find((g) => g.key === creatorFilter)!.label.toLowerCase()} applications.</div>
            ) : d.creators.filter((c) => CREATOR_GROUPS.find((g) => g.key === creatorFilter)!.match(c.status)).map((c) => (
              <div key={c.uid} className="case">
                <div className="row wrap">
                  <b>{c.name || c.email}</b><span className="small muted">{c.email}</span>
                  <span className={`chip ${creatorChip(c.status)}`}>{c.status}</span>
                  {c.status === "deleted" && c.prev_status && <span className="tiny faint">was {c.prev_status}</span>}
                  <span className="grow" /><span className="tiny faint">{timeAgo(c.created_at)}</span>
                </div>
                <div className="small"><a href={c.channel_url} target="_blank" rel="noopener noreferrer">{c.channel_url}</a> · {Number(c.followers).toLocaleString()} on {c.platform} · {c.tier} · {c.niche} · {c.country}</div>
                {c.other_links && <div className="small muted">Also: {c.other_links}</div>}
                <div className="small" style={{ whiteSpace: "pre-wrap" }}>{c.idea}</div>
                {c.video_url && <div className="small"><b>Video:</b> <a href={c.video_url} target="_blank" rel="noopener noreferrer">{c.video_url}</a></div>}
                {(c.starter_credits || c.reward_credits) ? <div className="tiny faint">Given so far: {(c.starter_credits || 0) + (c.reward_credits || 0)} AI edits</div> : null}
                <div className="row wrap">
                  {c.status === "pending" && <button className="btn sm primary" onClick={() => review(c.uid, "approve", c.suggested.starter)}>Approve (+{c.suggested.starter})</button>}
                  {(c.status === "posted" || c.status === "approved") && <button className="btn sm primary" disabled={!c.video_url} title={c.video_url ? "" : "Waiting for their video link"} onClick={() => review(c.uid, "complete", c.suggested.reward)}>Video checked (+{c.suggested.reward})</button>}
                  {c.status !== "completed" && c.status !== "rejected" && c.status !== "deleted" && <button className="btn sm ghost" onClick={() => review(c.uid, "reject")}>Reject</button>}
                  {c.status === "deleted"
                    ? <button className="btn sm" onClick={() => moderate(c.uid, "restore")}>Restore</button>
                    : <button className="btn sm ghost" onClick={() => moderate(c.uid, "delete")}>Delete</button>}
                </div>
              </div>
            ))}
          </div>
        ) : tab === "users" ? (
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

type PayoutEarning = { friend: string; email?: string | null; status: string; plan?: string; provider?: string; payment_id?: string; paid_at?: string; amount_usd: number; flags: string[] };
type AdminPayout = { id: string; uid: string; email?: string; amount_usd: number; amount_due_usd: number; method: string; destination: string; legal_name: string; country: string; status: "requested" | "paid" | "rejected"; requested_at: string; paid_at?: string | null; reference?: string | null; note?: string | null; earnings: PayoutEarning[] };

/** Referral payout requests (api/admin.py). Send the money in PayPal or Wise first, then mark it paid here. */
const PAY_METHOD: Record<string, string> = { paypal: "PayPal", wise: "Wise" };
function Payouts() {
  const { toast } = useApp();
  const [d, setD] = useState<{ payouts: AdminPayout[]; open: number } | null>(null);
  const [all, setAll] = useState(false);
  const load = useCallback(() => api<{ payouts: AdminPayout[]; open: number }>("/api/admin/payouts").then(setD).catch(() => setD(null)), []);
  useEffect(() => { load(); }, [load]);
  const run = async (fn: () => Promise<unknown>, done: string) => {
    try { await fn(); toast(done, "ok"); } catch (e: any) { toast(e.message, "error"); }
    load();
  };
  const paid = (p: AdminPayout) => {
    const reference = window.prompt(`Sent $${p.amount_due_usd.toFixed(2)} to ${p.destination} by ${PAY_METHOD[p.method] ?? p.method}? Paste the transaction ID.`);
    if (reference?.trim()) run(() => api(`/api/admin/payouts/${p.id}/paid`, { body: { reference: reference.trim() } }), "Marked paid and emailed them");
  };
  const reject = (p: AdminPayout) => {
    const note = window.prompt("Why not? (kept on record and shown to them)");
    if (!note?.trim()) return;
    const fraud = window.confirm("Cancel these earnings as abuse?\n\nOK: cancel them for good.\nCancel: give them back to the user's balance.");
    run(() => api(`/api/admin/payouts/${p.id}/rejected`, { body: { note: note.trim(), fraud } }), fraud ? "Rejected, earnings cancelled" : "Rejected, earnings returned");
  };
  const voidOne = (e: PayoutEarning) => {
    if (!window.confirm(`Cancel the referral earning for ${e.email || e.friend}? Do this if their payment was refunded.`)) return;
    run(() => api(`/api/admin/referral-earnings/${e.friend}/void`, { body: { note: "voided from the payout queue" } }), "Earning cancelled");
  };
  if (!d || (!d.payouts.length)) return null;
  const shown = all ? d.payouts : d.payouts.filter((p) => p.status === "requested");
  return (
    <section className="glass pad col" style={{ marginBottom: 16, gap: 10 }} aria-labelledby="admin-payouts">
      <div className="row wrap">
        <h2 id="admin-payouts" className="grow" style={{ margin: 0, fontSize: 18 }}>Referral payouts {d.open ? <span className="chip red">{d.open} to pay</span> : null}</h2>
        <label className="check small"><input type="checkbox" checked={all} onChange={(e) => setAll(e.target.checked)} /> <span>Show paid and rejected</span></label>
      </div>
      {!shown.length && <div className="small faint">No payout requests waiting.</div>}
      {shown.map((p) => (
        <div key={p.id} className="case">
          <div className="row wrap">
            <b>${p.amount_due_usd.toFixed(2)}</b>
            {p.amount_due_usd !== p.amount_usd && <span className="tiny faint">requested ${p.amount_usd.toFixed(2)}</span>}
            <span className="small">{PAY_METHOD[p.method] ?? p.method} · <span className="mono">{p.destination}</span></span>
            <span className={`chip ${p.status === "paid" ? "green" : p.status === "rejected" ? "red" : ""}`}>{p.status}</span>
            <span className="grow" /><span className="tiny faint">{timeAgo(p.requested_at)}</span>
          </div>
          <div className="small muted">{p.legal_name} · {p.country} · account {p.email || p.uid}{p.reference ? ` · ref ${p.reference}` : ""}{p.note ? ` · ${p.note}` : ""}</div>
          <div className="table-wrap"><table className="table">
            <thead><tr><th>Friend</th><th>Plan</th><th>Paid</th><th>Earning</th><th>Checks</th><th></th></tr></thead>
            <tbody>{p.earnings.map((e) => (
              <tr key={e.friend}>
                <td>{e.email || e.friend}</td><td>{e.plan} <span className="tiny faint">{e.provider}</span></td>
                <td className="nowrap">{e.paid_at?.slice(0, 10)}</td>
                <td><span className={`chip ${e.status === "void" ? "red" : ""}`}>{e.status}</span></td>
                <td>{e.flags.length ? e.flags.map((f) => <span key={f} className="chip red" style={{ marginRight: 4 }}>{f}</span>) : <span className="tiny faint">none</span>}</td>
                <td>{p.status === "requested" && e.status === "available" && <button className="btn sm ghost" onClick={() => voidOne(e)}>Cancel</button>}</td>
              </tr>
            ))}</tbody>
          </table></div>
          {p.status === "requested" && (
            <div className="row wrap">
              <button className="btn sm primary" disabled={p.amount_due_usd <= 0} onClick={() => paid(p)}>I've sent ${p.amount_due_usd.toFixed(2)}</button>
              <button className="btn sm ghost" onClick={() => reject(p)}>Reject</button>
            </div>
          )}
        </div>
      ))}
    </section>
  );
}

type ShowcaseItem = { id: string; status: "pending" | "used" | "not_used"; created_at: string; decided_at?: string | null; title: string; email: string; export_status: string; duration: number; width: number; height: number; consent_version: string; watch: string | null; file: string | null; thumb: string | null };

/** Videos offered to the showcase (api/showcase.py). "Used" pays the reward (once) and emails a thank-you. */
function Showcase() {
  const { toast } = useApp();
  const [d, setD] = useState<{ items: ShowcaseItem[]; reward: number } | null>(null);
  const [all, setAll] = useState(false);
  const [watching, setWatching] = useState<string | null>(null);
  const load = useCallback(() => api<{ items: ShowcaseItem[]; reward: number }>("/api/admin/showcase").then(setD).catch(() => setD(null)), []);
  useEffect(() => { load(); }, [load]);
  const decide = async (s: ShowcaseItem, decision: "used" | "not_used") => {
    if (decision === "used" && !window.confirm(`Mark "${s.title}" as used? ${s.email} gets ${d?.reward ?? 50} AI edits and a thank-you email.`)) return;
    try { await api(`/api/admin/showcase/${s.id}`, { body: { decision } }); toast(decision === "used" ? "Marked used, credits sent" : "Marked not used", "ok"); }
    catch (e: any) { toast(e.message, "error"); }
    load();
  };
  if (!d || !d.items.length) return null;
  const open = d.items.filter((s) => s.status === "pending").length;
  const shown = all ? d.items : d.items.filter((s) => s.status === "pending");
  return (
    <section className="glass pad col" style={{ marginBottom: 16, gap: 10 }} aria-labelledby="admin-showcase">
      <div className="row wrap">
        <h2 id="admin-showcase" className="grow" style={{ margin: 0, fontSize: 18 }}>Showcase offers {open ? <span className="chip accent">{open} to review</span> : null}</h2>
        <button className="btn sm ghost" onClick={() => setAll(!all)}>{all ? "Only to review" : `Show all (${d.items.length})`}</button>
      </div>
      {shown.length === 0 && <div className="small faint">Nothing to review.</div>}
      {shown.map((s) => (
        <div key={s.id} className="row wrap" style={{ gap: 10, alignItems: "center" }}>
          {s.thumb ? <img src={abs(s.thumb)} alt="" style={{ width: 56, height: 56, objectFit: "cover", borderRadius: 8 }} /> : <div style={{ width: 56, height: 56 }} />}
          <div className="grow" style={{ minWidth: 180 }}>
            <b>{s.title}</b>
            <div className="tiny faint">{s.email} · {s.width}×{s.height} · {Math.round(s.duration)} s · offered {timeAgo(s.created_at)} · consent {s.consent_version}{s.status !== "pending" ? ` · ${s.status.replace("_", " ")}` : ""}</div>
          </div>
          {s.watch && <button className="btn sm" onClick={() => setWatching(watching === s.id ? null : s.id)}>{watching === s.id ? "Hide" : "Watch"}</button>}
          {s.file && <a className="btn sm" href={abs(s.file)}>File</a>}
          {s.status !== "used" && <button className="btn sm primary" onClick={() => decide(s, "used")}>Used</button>}
          {s.status === "pending" && <button className="btn sm ghost" onClick={() => decide(s, "not_used")}>Not used</button>}
          {watching === s.id && s.watch && <video src={abs(s.watch)} controls playsInline style={{ width: "100%", maxHeight: 420, borderRadius: 10, background: "#000" }} />}
        </div>
      ))}
    </section>
  );
}
