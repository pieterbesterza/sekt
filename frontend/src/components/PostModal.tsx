import { useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { api } from "../api";
import { useApp } from "../App";
import type { ExportItem } from "../pages/Dashboard";
import { Icon } from "./Icon";
import Modal from "./Modal";

type Platform = { id: string; label: string };
type Account = { id: string; platform: string; name: string; label: string };
type Limits = { accounts_per_platform: number; schedule: boolean; ai_copy: boolean; schedule_days: number };
type Post = { id: string; account_id: string; platform: string; account_name: string; title: string; status: string; at: string; url: string; note: string; error: string; progress: number };
type Terms = { version: string; text: string; reward: number };

const STATUS: Record<string, string> = { scheduled: "Scheduled", queued: "Waiting", uploading: "Posting…", done: "Posted", failed: "Failed", canceled: "Canceled" };

/** Where a finished export goes next: straight to the connected platforms, and/or offered to SEKT's showcase. */
export default function PostModal({ e, onClose }: { e: ExportItem; onClose: () => void }) {
  const { toast } = useApp();
  const [platforms, setPlatforms] = useState<Platform[]>([]);
  const [accounts, setAccounts] = useState<Account[]>([]);
  const [limits, setLimits] = useState<Limits | null>(null);
  const [posts, setPosts] = useState<Post[]>([]);
  const [picked, setPicked] = useState<string[]>([]);
  const [title, setTitle] = useState(e.project_name || "");
  const [desc, setDesc] = useState("");
  const [tags, setTags] = useState("");
  const [when, setWhen] = useState("");
  const [busy, setBusy] = useState<"" | "post" | "ai" | "feature">("");
  const [terms, setTerms] = useState<Terms | null>(null);
  const [feature, setFeature] = useState<string | null>(null);

  const loadPosts = () => api<{ posts: Post[] }>(`/api/publish/posts?export_id=${e.id}`).then((r) => setPosts(r.posts)).catch(() => {});
  useEffect(() => {
    api<{ platforms: Platform[]; accounts: Account[]; limits: Limits }>("/api/publish/accounts").then((r) => {
      setPlatforms(r.platforms); setAccounts(r.accounts); setLimits(r.limits);
      setPicked(r.accounts.length === 1 ? [r.accounts[0].id] : []);
      if (r.platforms.length) loadPosts();
    }).catch(() => {});
    api<Terms>("/api/showcase/terms").then(setTerms).catch(() => {});
    api<{ status: string | null }>(`/api/exports/${e.id}/showcase`).then((r) => setFeature(r.status)).catch(() => {});
  }, [e.id]); // eslint-disable-line react-hooks/exhaustive-deps
  // posts going out right now: keep their status fresh
  useEffect(() => {
    if (!posts.some((p) => p.status === "queued" || p.status === "uploading")) return;
    const t = window.setTimeout(loadPosts, 3000);
    return () => window.clearTimeout(t);
  }, [posts]); // eslint-disable-line react-hooks/exhaustive-deps

  const connect = async (platform: string) => {
    try { window.location.href = (await api<{ url: string }>(`/api/publish/connect/${platform}`, { method: "POST" })).url; }
    catch (err: any) { toast(err.message, "error"); }
  };
  const suggest = async () => {
    setBusy("ai");
    try {
      const r = await api<{ title: string; description: string; hashtags: string[] }>(`/api/exports/${e.id}/publish/suggest`, { method: "POST" });
      setTitle(r.title); setDesc(r.description); setTags(r.hashtags.join(" "));
    } catch (err: any) { toast(err.message, "error"); }
    finally { setBusy(""); }
  };
  const post = async () => {
    if (!picked.length) return toast("Pick at least one account", "error");
    if (!title.trim()) return toast("Give it a title", "error");
    setBusy("post");
    try {
      await api(`/api/exports/${e.id}/publish`, { body: {
        account_ids: picked, title: title.trim(), description: desc.trim(),
        hashtags: tags.split(/[\s,]+/).filter(Boolean), at: when ? new Date(when).toISOString() : null } });
      toast(when ? "Scheduled" : "Posting now", "ok");
      setWhen("");
      loadPosts();
    } catch (err: any) { toast(err.message, "error"); }
    finally { setBusy(""); }
  };
  const cancel = async (p: Post) => {
    try { await api(`/api/publish/posts/${p.id}`, { method: "DELETE" }); loadPosts(); }
    catch (err: any) { toast(err.message, "error"); }
  };
  const toggleFeature = async (on: boolean) => {
    if (!terms) return;
    setBusy("feature");
    try {
      const r = on ? await api<{ status: string | null }>(`/api/exports/${e.id}/showcase`, { body: { consent: true, version: terms.version } })
        : await api<{ status: string | null }>(`/api/exports/${e.id}/showcase`, { method: "DELETE" });
      setFeature(r.status);
      toast(on ? "Offered. We'll email you if we use it." : "Withdrawn. It's out of our queue.", "ok");
    } catch (err: any) { toast(err.message, "error"); }
    finally { setBusy(""); }
  };

  const minLocal = new Date(Date.now() + 5 * 60_000 - new Date().getTimezoneOffset() * 60_000).toISOString().slice(0, 16);
  const maxLocal = new Date(Date.now() + (limits?.schedule_days ?? 30) * 86400_000 - new Date().getTimezoneOffset() * 60_000).toISOString().slice(0, 16);
  return (
    <Modal onClose={onClose}>
      <div className="row"><h2 className="grow">Post it</h2><button className="btn sm icon ghost" onClick={onClose} aria-label="Close"><Icon name="x" /></button></div>
      <div className="muted small" style={{ marginTop: 6 }}><b>{e.project_name} v{e.version}</b> · {e.preset_label}</div>

      {platforms.length > 0 && limits && (
        <section className="post-sec">
          <h3>Post to your accounts</h3>
          <div className="post-accts">
            {accounts.map((a) => (
              <label key={a.id} className={`post-acct ${picked.includes(a.id) ? "on" : ""}`}>
                <input type="checkbox" checked={picked.includes(a.id)}
                  onChange={(ev) => setPicked((p) => ev.target.checked ? [...p, a.id] : p.filter((x) => x !== a.id))} />
                <span className="grow"><b>{a.name}</b><span className="tiny faint">{a.label}</span></span>
              </label>
            ))}
            {platforms.filter((p) => accounts.filter((a) => a.platform === p.id).length < limits.accounts_per_platform).map((p) => (
              <button key={p.id} className="btn sm" onClick={() => connect(p.id)}><Icon name="plus" size={13} /> Connect {p.label}</button>
            ))}
          </div>
          {accounts.length > 0 && <>
            <div className="post-fields">
              <div className="row" style={{ gap: 8, alignItems: "baseline" }}>
                <label className="tiny faint grow" htmlFor="post-title">Title</label>
                {limits.ai_copy ? <button className="btn sm ghost" disabled={!!busy} onClick={suggest}>{busy === "ai" ? <span className="spinner" /> : <><Icon name="sparkles" size={13} /> Write it for me</>}</button>
                  : <Link className="tiny faint" to="/pricing"><Icon name="lock" size={11} /> AI-written copy on Creator</Link>}
              </div>
              <input id="post-title" className="input" maxLength={100} value={title} onChange={(ev) => setTitle(ev.target.value)} />
              <label className="tiny faint" htmlFor="post-desc">Description</label>
              <textarea id="post-desc" className="input" rows={3} maxLength={4000} value={desc} onChange={(ev) => setDesc(ev.target.value)} />
              <label className="tiny faint" htmlFor="post-tags">Hashtags</label>
              <input id="post-tags" className="input" placeholder="#garden #diy" value={tags} onChange={(ev) => setTags(ev.target.value)} />
              <label className="tiny faint" htmlFor="post-when">When</label>
              {limits.schedule ? (
                <input id="post-when" className="input" type="datetime-local" min={minLocal} max={maxLocal} value={when} onChange={(ev) => setWhen(ev.target.value)} />
              ) : <div className="tiny faint" id="post-when">Right away. <Link to="/pricing">Scheduling is on Creator and Pro.</Link></div>}
            </div>
            <div className="row" style={{ justifyContent: "flex-end", marginTop: 14 }}>
              <button className="btn primary" disabled={!!busy || !picked.length} onClick={post}>{busy === "post" ? <span className="spinner" /> : when ? "Schedule" : "Post now"}</button>
            </div>
          </>}
          {posts.length > 0 && (
            <ul className="post-list">
              {posts.map((p) => (
                <li key={p.id}>
                  <span className="grow"><b>{p.account_name}</b> <span className="tiny faint">{p.platform}</span>
                    <span className="tiny faint" style={{ display: "block" }}>
                      {STATUS[p.status] ?? p.status}{p.status === "scheduled" ? ` · ${new Date(p.at).toLocaleString()}` : ""}
                      {p.status === "failed" && p.error ? ` · ${p.error}` : ""}{p.note ? ` · ${p.note}` : ""}
                    </span>
                  </span>
                  {p.url && <a className="btn sm" href={p.url} target="_blank" rel="noopener noreferrer">Open</a>}
                  {(p.status === "scheduled" || p.status === "queued") && <button className="btn sm ghost" onClick={() => cancel(p)}>Cancel</button>}
                </li>
              ))}
            </ul>
          )}
        </section>
      )}

      {terms && (
        <section className="post-sec">
          <h3>Feature my video</h3>
          <label className="share-remix">
            <input type="checkbox" checked={!!feature} disabled={busy === "feature" || feature === "used"} onChange={(ev) => toggleFeature(ev.target.checked)} />
            <span className="grow">
              <b>Offer it to SEKT's showcase</b>
              <span className="tiny faint">{terms.text}</span>
              {feature && <span className="tiny" style={{ display: "block", marginTop: 4 }}>
                {feature === "used" ? `We're using it. Thanks! ${terms.reward} free AI edits are in your wallet.` : feature === "not_used" ? "We didn't pick it this time. It stays offered." : "Offered. We'll email you if we use it."}
              </span>}
            </span>
          </label>
          {feature === "used" && <button className="btn sm ghost" style={{ marginTop: 8 }} disabled={busy === "feature"} onClick={() => toggleFeature(false)}>Withdraw consent</button>}
        </section>
      )}
    </Modal>
  );
}
