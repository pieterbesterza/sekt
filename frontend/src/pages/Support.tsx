import { isApp } from "../native";
import { useEffect, useState } from "react";
import { api, timeAgo } from "../api";
import { useApp } from "../App";
import { BRAND, COMMUNITY } from "../config";
import { Icon } from "../components/Icon";
import { useTitle } from "../title";

type Ticket = { id: string; kind: string; subject: string; status: string; created_at: string };

const KINDS = [
  { id: "support", icon: "help", label: "I need help", hint: "Something isn't working or you're stuck" },
  { id: "suggestion", icon: "bulb", label: "Suggest an idea", hint: "A feature or change you'd like" },
  { id: "bug", icon: "alert", label: "Report a bug", hint: "Something broke or looks wrong" },
  { id: "billing", icon: "wand", label: "Billing & credits", hint: "Plans, payments or credits" },
] as const;

const CHANNELS = [
  { key: "youtube", name: "YouTube", body: "Tutorials, tips and new features in action.", cta: "Watch", cls: "ch-yt",
    svg: "M23 7.2a3 3 0 0 0-2.1-2.1C19 4.6 12 4.6 12 4.6s-7 0-8.9.5A3 3 0 0 0 1 7.2 31 31 0 0 0 .5 12a31 31 0 0 0 .5 4.8 3 3 0 0 0 2.1 2.1c1.9.5 8.9.5 8.9.5s7 0 8.9-.5a3 3 0 0 0 2.1-2.1 31 31 0 0 0 .5-4.8 31 31 0 0 0-.5-4.8zM9.7 15.1V8.9l5.8 3.1z" },
  { key: "instagram", name: "Instagram", body: "Edits made with SEKT, tips and behind the scenes.", cta: "Follow", cls: "ch-ig",
    svg: "M12 2.2c3.2 0 3.6 0 4.8.1 3.3.1 4.8 1.7 4.9 4.9.1 1.3.1 1.6.1 4.8s0 3.6-.1 4.8c-.1 3.2-1.7 4.8-4.9 4.9-1.3.1-1.6.1-4.8.1s-3.6 0-4.8-.1c-3.3-.1-4.8-1.7-4.9-4.9C2.2 15.6 2.2 15.2 2.2 12s0-3.6.1-4.8C2.4 3.9 3.9 2.4 7.2 2.3c1.2-.1 1.6-.1 4.8-.1zM12 0C8.7 0 8.3 0 7.1.1 2.7.3.3 2.7.1 7.1 0 8.3 0 8.7 0 12s0 3.7.1 4.9c.2 4.4 2.6 6.8 7 7 1.2.1 1.6.1 4.9.1s3.7 0 4.9-.1c4.4-.2 6.8-2.6 7-7 .1-1.2.1-1.6.1-4.9s0-3.7-.1-4.9c-.2-4.4-2.6-6.8-7-7C15.7 0 15.3 0 12 0zm0 5.8a6.2 6.2 0 1 0 0 12.4 6.2 6.2 0 0 0 0-12.4zM12 16a4 4 0 1 1 0-8 4 4 0 0 1 0 8zm6.4-11.8a1.4 1.4 0 1 0 0 2.9 1.4 1.4 0 0 0 0-2.9z" },
  { key: "reddit", name: "Reddit", body: "Share your edits, ask questions, vote on ideas.", cta: "Join", cls: "ch-rd",
    svg: "M22 12.1a2.2 2.2 0 0 0-3.7-1.6 10.8 10.8 0 0 0-5.8-1.8l1-4.6 3.2.7a1.6 1.6 0 1 0 .2-1l-3.6-.8a.5.5 0 0 0-.6.4l-1.1 5.3a10.8 10.8 0 0 0-5.9 1.8 2.2 2.2 0 1 0-2.4 3.6 4.4 4.4 0 0 0 0 .7c0 3.6 4.2 6.5 9.3 6.5s9.3-2.9 9.3-6.5a4.4 4.4 0 0 0 0-.7 2.2 2.2 0 0 0 1.1-2zM7 13.7a1.6 1.6 0 1 1 1.6 1.6A1.6 1.6 0 0 1 7 13.7zm8.9 4.2a5.8 5.8 0 0 1-3.9 1.2 5.8 5.8 0 0 1-3.9-1.2.4.4 0 0 1 .6-.6 5 5 0 0 0 3.3 1 5 5 0 0 0 3.3-1 .4.4 0 1 1 .6.6zm-.3-2.6a1.6 1.6 0 1 1 1.6-1.6 1.6 1.6 0 0 1-1.6 1.6z" },
] as const;

export default function Support() {
  useTitle("Support");
  const { toast } = useApp();
  const [kind, setKind] = useState<string>("support");
  const [subject, setSubject] = useState("");
  const [message, setMessage] = useState("");
  const [busy, setBusy] = useState(false);
  const [sent, setSent] = useState<string | null>(null);
  const [mine, setMine] = useState<Ticket[]>([]);

  const loadMine = () => api<Ticket[]>("/api/support").then(setMine).catch(() => {});
  useEffect(() => { loadMine(); }, []);

  const submit = async (e: React.FormEvent) => {
    e.preventDefault();
    setBusy(true);
    try {
      const r = await api<{ reference: string }>("/api/support", { body: { kind, subject: subject.trim(), message: message.trim(), page: document.referrer.slice(0, 300) } });
      setSent(r.reference);
      setSubject("");
      setMessage("");
      loadMine();
    } catch (err: any) {
      toast(err.message, "error");
    } finally {
      setBusy(false);
    }
  };
  const k = KINDS.find((x) => x.id === kind)!;

  return (
    <>
      {!isApp && <div className="topbar"><div className="grow"><h1>Support</h1><div className="muted">Get help, share ideas and meet other creators.</div></div></div>}

      <div className="community-grid">
        {CHANNELS.map((c) => {
          const url = COMMUNITY[c.key];
          return (
            <a key={c.key} className={`glass community ${c.cls} ${url ? "" : "soon"}`} href={url || undefined} target="_blank" rel="noopener noreferrer"
              aria-disabled={!url} onClick={(e) => !url && e.preventDefault()}>
              <span className="ch-logo"><svg viewBox="0 0 24 24" width="22" height="22" fill="currentColor" aria-hidden="true"><path d={c.svg} /></svg></span>
              <div className="grow">
                <div className="row" style={{ gap: 8 }}><b>{c.name}</b>{!url && <span className="chip tiny">Coming soon</span>}</div>
                <div className="small muted">{c.body}</div>
              </div>
              {url && <span className="btn sm">{c.cta}</span>}
            </a>
          );
        })}
      </div>

      <div className="support-grid">
        <section className="glass pad col" style={{ gap: 14 }}>
          <div className="row"><Icon name="chat" /><h2 className="grow">Send us a message</h2></div>
          {sent ? (
            <div className="support-sent">
              <span className="sent-ico"><Icon name="check" size={22} /></span>
              <div className="grow">
                <b>Thanks, we've got it.</b>
                <div className="small muted">Reference #{sent}. We read every message and reply by email, usually within a day or two.</div>
              </div>
              <button className="btn sm" onClick={() => setSent(null)}>Send another</button>
            </div>
          ) : (
            <form className="col" style={{ gap: 14 }} onSubmit={submit}>
              <div className="kind-grid" role="radiogroup" aria-label="What is this about?">
                {KINDS.map((x) => (
                  <button type="button" key={x.id} role="radio" aria-checked={kind === x.id} className={`kind ${kind === x.id ? "on" : ""}`} onClick={() => setKind(x.id)}>
                    <Icon name={x.icon} size={18} /><b>{x.label}</b><span>{x.hint}</span>
                  </button>
                ))}
              </div>
              <label className="field"><span>Subject</span>
                <input className="input" value={subject} onChange={(e) => setSubject(e.target.value)} maxLength={120} required minLength={3}
                  placeholder={kind === "suggestion" ? "e.g. Let me pick the caption font" : kind === "bug" ? "e.g. Export stuck at 90%" : "A few words about it"} />
              </label>
              <label className="field"><span>{kind === "suggestion" ? "Your idea" : "What happened?"}</span>
                <textarea className="input" rows={6} value={message} onChange={(e) => setMessage(e.target.value)} maxLength={4000} required minLength={10}
                  placeholder={kind === "suggestion" ? "What would you like SEKT to do, and how would it help you?" : "Tell us what you did, what you expected and what happened instead. Project names help."} />
                <span className="tiny faint">{message.length}/4000</span>
              </label>
              <div className="row wrap">
                <button className="btn primary" disabled={busy || subject.trim().length < 3 || message.trim().length < 10}>
                  {busy ? <span className="spinner" /> : <Icon name="send" size={15} />} Send {k.label.toLowerCase().startsWith("i need") ? "request" : k.id === "suggestion" ? "idea" : "report"}
                </button>
                <span className="tiny faint">We reply to your account email. Or write to {BRAND.support}.</span>
              </div>
            </form>
          )}
        </section>

        <aside className="col" style={{ gap: 16 }}>
          <section className="glass pad col" style={{ gap: 10 }}>
            <div className="row"><Icon name="sparkles" /><h3 className="grow">Quick answers</h3></div>
            <details className="faq"><summary>What costs a credit?</summary><p className="small muted">An AI edit costs one credit (two with Opus). Instant edits like “make it vertical”, the styles, editing by hand on the timeline or transcript, and failed edits are free.</p></details>
            <details className="faq"><summary>How do I free up storage?</summary><p className="small muted">On the Dashboard, click “Free up” on the Storage card. Clearing old previews is always safe.</p></details>
            <details className="faq"><summary>Can I use my own music?</summary><p className="small muted">Yes. In the editor, click Music and upload an MP3, M4A or WAV you own or have a licence for.</p></details>
            <details className="faq"><summary>How long are my uploads kept?</summary><p className="small muted">Original uploads are kept 7 days on Free and 30 days on paid plans. Download your exports to keep them.</p></details>
          </section>
          {mine.length > 0 && (
            <section className="glass pad col" style={{ gap: 8 }}>
              <h3>Your messages</h3>
              {mine.map((t) => (
                <div key={t.id} className="row small" style={{ gap: 8 }}>
                  <span className="grow ellipsis">{t.subject}</span>
                  <span className={`chip tiny ${t.status === "closed" || t.status === "actioned" ? "green" : ""}`}>{t.status === "received" ? "sent" : t.status === "in_progress" || t.status === "reviewing" ? "in progress" : t.status === "waiting" ? "waiting on you" : t.status}</span>
                  <span className="tiny faint nowrap">{timeAgo(t.created_at)}</span>
                </div>
              ))}
            </section>
          )}
        </aside>
      </div>
    </>
  );
}
