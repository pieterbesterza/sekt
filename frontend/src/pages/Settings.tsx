import { useEffect, useRef, useState } from "react";
import { abs, api, downloadJson, fmtBytes } from "../api";
import { useApp, type Me } from "../App";
import { useNavigate } from "react-router-dom";
import { startTutorial } from "../tutorial";
import { Icon } from "../components/Icon";
import Modal from "../components/Modal";
import StorageModal from "../components/StorageModal";
import BillingSection from "./BillingSection";
import { cookieChoice, setCookieChoice } from "../consent";
import { isApp } from "../native";
import { fastUploadSupported, keepOriginals, setKeepOriginals } from "../fastUpload";
import { Link } from "react-router-dom";
import { logOut } from "../firebase";
import { setDecorations, useHoliday } from "../holiday/advent";

type Usage = { storage_bytes: number; storage_limit: number };

const SIGNUP_NOTE: Record<string, string> = {
  disposable_email: "Free sign-up credits aren't available for temporary email addresses. Instant edits and styles still work, and you can buy credits or pick a plan.",
  inbox_already_used: "This email inbox already received free sign-up credits on another account. You can buy credits or pick a plan.",
  ip_limit: "Free sign-up credits are limited per network each day. Yours will be added on a later visit.",
  daily_limit: "Today's free sign-up credits have run out. Yours will be added on a later visit.",
};

export default function Settings() {
  const { me, setMe, models, toast, reloadMe } = useApp();
  const nav = useNavigate();
  const [guiding, setGuiding] = useState(false);
  const openGuide = async () => {
    setGuiding(true);
    try {
      const to = await startTutorial();
      await reloadMe();
      nav(to);
    } catch (e: any) {
      toast(e.message, "error");
      setGuiding(false);
    }
  };
  const [usage, setUsage] = useState<Usage | null>(null);
  const [deleting, setDeleting] = useState(false);
  const [storageOpen, setStorageOpen] = useState(false);
  const [confirm, setConfirm] = useState("");

  useEffect(() => {
    api<Usage>("/api/usage").then(setUsage).catch(() => {});
    document.title = "Settings · SEKT";
  }, []);
  if (!me) return null;

  const patch = async (body: any) => {
    try {
      const r = await api<{ user: Me }>("/api/settings", { method: "PATCH", body });
      setMe({ ...me, ...r.user });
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
      {!isApp && <div className="topbar"><div className="grow"><h1>Settings</h1><div className="muted">Your profile, plan, AI editing and data.</div></div></div>}
      <div className="settings-grid">
        <Profile />
        <Publishing />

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
              <Link className="btn" to="/wallet"><Icon name="wand" size={15} /> Open wallet: buy credits and see history</Link>
            </>
          ) : (
            <p className="muted small">Instant edits work on every plan: “make it vertical”, “add captions”, “make it 30 seconds”, “warmer”, “undo”.</p>
          )}
        </section>

        <section className="glass pad col" style={{ gap: 12 }}>
          <div className="row"><Icon name="chart" /><h2 className="grow">Referrals</h2></div>
          <p className="muted small">See who opened your invite link, who signed up and subscribed, and what you've earned, charted day by day. Request payouts and share your link from there too.</p>
          <div className="row" style={{ flexWrap: "wrap", gap: 8 }}>
            <Link className="btn primary" to="/referrals/dashboard"><Icon name="chart" size={15} /> Open referral dashboard</Link>
            <Link className="btn" to="/referrals"><Icon name="share" size={15} /> Refer and earn</Link>
          </div>
        </section>

        <Preferences />

        <BillingSection />

        <BrandKit />

        {!isApp && <CookieSettings />}

        {!isApp && <UploadSettings />}

        {!isApp && <HolidaySettings />}

        <EmailSettings />

        <section className="glass pad col" style={{ gap: 12 }}>
          <div className="row"><Icon name="help" /><h2 className="grow">First-video guide</h2></div>
          <div className="small muted">Walks you through adding clips, asking for an edit and exporting, on a new project.</div>
          <div><button className="btn" disabled={guiding} onClick={openGuide}><Icon name="play" size={15} /> Start the guide</button></div>
        </section>

        <section className="glass pad col" style={{ gap: 12 }}>
          <div className="row"><Icon name="database" /><h2 className="grow">Your data</h2></div>
          {usage && <div className="small muted">Storage used: {fmtBytes(usage.storage_bytes)} of {fmtBytes(usage.storage_limit)} (your plan's limit). Download your exports: original uploads are deleted after a while (7 days on Free, 30 on paid plans).</div>}
          <div className="row wrap">
            <button className="btn primary" onClick={() => setStorageOpen(true)}><Icon name="broom" size={15} /> Free up storage</button>
            <button className="btn" onClick={() => downloadJson("/api/account/export", "sekt-my-data.json").catch((e) => toast(e.message, "error"))}><Icon name="download" size={15} /> Download my data</button>
            <button className="btn danger" onClick={() => setDeleting(true)}><Icon name="trash" size={15} /> Delete my account</button>
          </div>
        </section>

        {isApp && ( // the website has these in its sidebar and footer
          <section className="glass pad col app-links" style={{ gap: 2 }}>
            <Link className="list-row" to="/support"><Icon name="help" /><span className="grow">Help and support</span><Icon name="chevdown" size={16} className="chev" /></Link>
            <Link className="list-row" to="/legal/terms"><Icon name="text" /><span className="grow">Terms of service</span><Icon name="chevdown" size={16} className="chev" /></Link>
            <Link className="list-row" to="/legal/privacy"><Icon name="eye" /><span className="grow">Privacy policy</span><Icon name="chevdown" size={16} className="chev" /></Link>
            <button className="list-row" onClick={() => logOut()}><Icon name="logout" /><span className="grow">Sign out</span><span className="small faint ellipsis">{me.email}</span></button>
          </section>
        )}
      </div>
      {storageOpen && <StorageModal onClose={() => setStorageOpen(false)} onChange={() => api<Usage>("/api/usage").then(setUsage).catch(() => {})} />}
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

/** The display name used around the site ("Good morning, <name>", the sidebar). Sign-in email stays as it is. */
function Profile() {
  const { me, setMe, toast } = useApp();
  const [name, setName] = useState(me?.name ?? "");
  const [busy, setBusy] = useState(false);
  if (!me) return null;
  const clean = name.trim().replace(/\s+/g, " ");
  const changed = clean !== me.name;
  const save = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!clean || !changed) return;
    setBusy(true);
    try {
      const r = await api<{ user: Me }>("/api/settings", { method: "PATCH", body: { name: clean } });
      setMe({ ...me, ...r.user });
      setName(r.user.name);
      toast("Name saved", "ok");
    } catch (err: any) {
      toast(err.message, "error");
    } finally {
      setBusy(false);
    }
  };
  return (
    <section className="glass pad col" style={{ gap: 12 }}>
      <div className="row"><Icon name="text" /><h2 className="grow">Profile</h2></div>
      <form className="col" style={{ gap: 12 }} onSubmit={save}>
        <label className="field"><span>Display name</span>
          <input className="input" value={name} onChange={(e) => setName(e.target.value)} maxLength={60} required autoComplete="nickname" placeholder="What should we call you?" />
          <span className="tiny faint">Shown on your dashboard and in the menu. Your sign-in email stays the same.</span>
        </label>
        <div className="row wrap" style={{ gap: 8 }}>
          <button className="btn primary" disabled={busy || !clean || !changed}>{busy ? <span className="spinner" /> : <Icon name="check" size={15} />} Save name</button>
          {changed && <button type="button" className="btn ghost" onClick={() => setName(me.name)}>Cancel</button>}
        </div>
      </form>
      <div className="small muted">Signed in as <b>{me.email}</b>.</div>
    </section>
  );
}

function CookieSettings() {
  const { toast } = useApp();
  const [choice, setChoice] = useState(cookieChoice());
  const pick = (c: "ads" | "essential") => { setCookieChoice(c); setChoice(c); toast("Cookie choice saved", "ok"); };
  return (
    <section className="glass pad col" style={{ gap: 12 }}>
      <div className="row"><Icon name="eye" /><h2 className="grow">Cookies</h2></div>
      <p className="muted small">Essential storage keeps you signed in and is always on. Advertising cookies (Google Ads) only help us see which of our ads lead to sign-ups. <Link to="/legal/cookies">Details</Link></p>
      <div className="row wrap" style={{ gap: 8 }}>
        <button className={`btn sm ${choice === "essential" || !choice ? "primary" : ""}`} onClick={() => pick("essential")}>Essential only</button>
        <button className={`btn sm ${choice === "ads" ? "primary" : ""}`} onClick={() => pick("ads")}>Allow advertising cookies</button>
      </div>
    </section>
  );
}

type Brand = { color: string | null; logo: string | null };
const SUGGESTED = ["#88C5EC", "#FFE14D", "#F472B6", "#34D399", "#A78BFA", "#FB923C"];

/** Logo + brand colour: one click in the editor puts the logo in a corner and the colour on the captions. */
function BrandKit() {
  const { toast } = useApp();
  const [b, setB] = useState<Brand | null>(null);
  const [busy, setBusy] = useState(false);
  const fileRef = useRef<HTMLInputElement>(null);
  useEffect(() => {
    api<Brand>("/api/brand").then(setB).catch(() => setB({ color: null, logo: null }));
  }, []);
  const upload = async (f: File | undefined) => {
    if (!f) return;
    if (f.size > 3 * 1024 * 1024) return toast("Logos can be up to 3 MB.", "error");
    const form = new FormData();
    form.append("file", f);
    setBusy(true);
    try {
      setB(await api<Brand>("/api/brand/logo", { body: form }));
      toast("Logo saved", "ok");
    } catch (e: any) {
      toast(e.message, "error");
    } finally {
      setBusy(false);
      if (fileRef.current) fileRef.current.value = "";
    }
  };
  const removeLogo = async () => setB(await api<Brand>("/api/brand/logo", { method: "DELETE" }));
  const setColor = async (color: string | null) => {
    try {
      setB(await api<Brand>("/api/brand", { method: "PUT", body: { color } }));
    } catch (e: any) {
      toast(e.message, "error");
    }
  };
  return (
    <section className="glass pad col" style={{ gap: 12 }}>
      <div className="row"><Icon name="sparkles" /><h2 className="grow">Brand kit</h2></div>
      <p className="muted small">Add your logo and colour once. In the editor, “Add my logo” puts it in a corner of the video and “Use my brand colour” colours the captions. You can also type “add my logo”.</p>
      <div className="brand-logo">{b?.logo ? <img src={abs(b.logo)} alt="Your logo" /> : <span className="small faint" style={{ padding: 12, textAlign: "center" }}>No logo yet · PNG with a transparent background works best</span>}</div>
      <input ref={fileRef} type="file" accept="image/png,image/jpeg,image/webp" hidden onChange={(e) => upload(e.target.files?.[0])} />
      <div className="row wrap" style={{ gap: 8 }}>
        <button className="btn sm" disabled={busy} onClick={() => fileRef.current?.click()}>{busy ? <span className="spinner" /> : <Icon name="upload" size={15} />} {b?.logo ? "Replace logo" : "Upload logo"}</button>
        {b?.logo && <button className="btn sm ghost danger" onClick={removeLogo}>Remove</button>}
      </div>
      <div className="small" style={{ fontWeight: 600, marginTop: 4 }}>Brand colour</div>
      <div className="row wrap" style={{ gap: 8 }}>
        {SUGGESTED.map((c) => (
          <button key={c} className="swatch" title={c} aria-label={`Use ${c}`} onClick={() => setColor(c)}
            style={{ background: c, outline: b?.color === c ? "2px solid #fff" : "none", outlineOffset: 2 }} />
        ))}
        <label className="swatch" title="Pick any colour" style={{ display: "grid", placeItems: "center", overflow: "hidden", position: "relative" }}>
          <Icon name="plus" size={16} />
          <input type="color" value={b?.color ?? "#88C5EC"} onChange={(e) => setColor(e.target.value)} style={{ position: "absolute", inset: 0, opacity: 0, cursor: "pointer" }} aria-label="Pick a brand colour" />
        </label>
        {b?.color && <span className="chip tiny" style={{ borderColor: b.color }}>{b.color}</span>}
        {b?.color && <button className="btn sm ghost" onClick={() => setColor(null)}>Clear</button>}
      </div>
    </section>
  );
}

type Rule = { id: string; text: string; kind: string | null; active: boolean };

/** Editing preferences the AI follows on every edit ("Keep captions small and low"). Saved from "Remember this?" in
 *  the editor, or written here. Free keeps 3; paid plans keep all of them. */
function Preferences() {
  const { toast } = useApp();
  const [rules, setRules] = useState<Rule[] | null>(null);
  const [limit, setLimit] = useState<number | null>(null);
  const [editing, setEditing] = useState<string | null>(null);
  const [draft, setDraft] = useState("");
  const [adding, setAdding] = useState("");
  const [busy, setBusy] = useState(false);
  const take = (r: { rules: Rule[]; limit?: number | null }) => { setRules(r.rules); if (r.limit !== undefined) setLimit(r.limit); };
  useEffect(() => { api<{ rules: Rule[]; limit: number | null }>("/api/taste").then(take).catch(() => setRules([])); }, []);
  const run = async (f: () => Promise<unknown>): Promise<boolean> => {
    setBusy(true);
    try {
      await f();
      take(await api<{ rules: Rule[]; limit: number | null }>("/api/taste"));
      return true;
    } catch (e: any) {
      toast(e.message, "error");
      return false;
    } finally {
      setBusy(false);
    }
  };
  const full = limit !== null && rules !== null && rules.length >= limit;
  return (
    <section className="glass pad col" style={{ gap: 12 }} id="preferences">
      <div className="row"><Icon name="bulb" /><h2 className="grow">Editing preferences</h2>
        {rules && limit !== null && <span className="chip tc">{Math.min(rules.length, limit)} of {limit}</span>}</div>
      <p className="muted small">The AI follows these on every edit. When you correct the same thing twice, it offers to remember it.</p>
      {rules === null ? <div className="spinner" /> : rules.length === 0 ? (
        <div className="small faint">Nothing saved yet.</div>
      ) : (
        <ul className="pref-list">
          {rules.map((r) => (
            <li key={r.id} className={r.active ? "" : "off"}>
              {editing === r.id ? (
                <form className="row grow" style={{ gap: 6 }} onSubmit={(e) => { e.preventDefault(); run(() => api(`/api/taste/${r.id}`, { method: "PATCH", body: { text: draft } })).then((ok) => ok && setEditing(null)); }}>
                  <input className="input sm grow" value={draft} maxLength={140} autoFocus onChange={(e) => setDraft(e.target.value)} aria-label="Preference" />
                  <button className="btn xs primary" disabled={busy || !draft.trim()}>Save</button>
                  <button type="button" className="btn xs ghost" onClick={() => setEditing(null)}>Cancel</button>
                </form>
              ) : (
                <>
                  <span className="grow">{r.text}{!r.active && <span className="tiny faint"> · not in use on Free</span>}</span>
                  <button className="btn xs icon ghost" disabled={busy} onClick={() => { setEditing(r.id); setDraft(r.text); }} aria-label={`Edit “${r.text}”`} title="Edit"><Icon name="pencil" size={13} /></button>
                  <button className="btn xs icon ghost" disabled={busy} onClick={() => run(() => api(`/api/taste/${r.id}`, { method: "DELETE" }))} aria-label={`Delete “${r.text}”`} title="Delete"><Icon name="trash" size={13} /></button>
                </>
              )}
            </li>
          ))}
        </ul>
      )}
      {full ? (
        <div className="small muted">Free keeps 3 preferences. <Link className="link" to="/pricing">Creator keeps all of them</Link>, or delete one to add another.</div>
      ) : (
        <form className="row" style={{ gap: 6 }} onSubmit={(e) => { e.preventDefault(); const t = adding; run(() => api("/api/taste", { body: { text: t } })).then((ok) => ok && setAdding("")); }}>
          <input className="input sm grow" value={adding} maxLength={140} placeholder="e.g. Keep captions small and low" onChange={(e) => setAdding(e.target.value)} aria-label="New preference" />
          <button className="btn xs" disabled={busy || !adding.trim()}><Icon name="plus" size={12} /> Add</button>
        </form>
      )}
    </section>
  );
}

/** Fast upload (prompt 03.3): clips over 200 MB become 1080p H.264 in the browser before they upload. Pro can keep
 *  untouched originals instead, for 4K exports. */
function UploadSettings() {
  const { me } = useApp();
  const pro = me?.plan === "pro";
  const [keep, setKeep] = useState(() => pro && keepOriginals());
  const supported = fastUploadSupported();
  const pick = (v: boolean) => { setKeep(v); setKeepOriginals(v); };
  return (
    <section className="glass pad col" style={{ gap: 12 }}>
      <div className="row"><Icon name="upload" /><h2 className="grow">Uploads</h2>{!pro && <span className="chip accent">4K originals on Pro</span>}</div>
      <div className="small muted">
        {supported
          ? "Clips over 200 MB are turned into a 1080p copy in your browser first, so they upload in a fraction of the time. HDR clips go up as they are, so their colour can be handled properly."
          : "This browser can't make fast-upload copies, so clips upload as they are."}
      </div>
      {supported && (
        <div className="seg-toggle" role="radiogroup" aria-label="Big clips" style={{ alignSelf: "flex-start" }}>
          <button role="radio" aria-checked={!keep} className={!keep ? "on" : ""} onClick={() => pick(false)}>Fast upload (1080p)</button>
          <button role="radio" aria-checked={keep} className={keep ? "on" : ""} disabled={!pro} onClick={() => pick(true)}>Keep 4K originals</button>
        </div>
      )}
      {!pro && supported && <div className="tiny faint">Keeping untouched 4K originals for 4K exports is on Pro. <Link to="/pricing">See plans</Link></div>}
    </section>
  );
}

/** The season's snow, lights and logo hat, on or off on this device. Only shown while the advent season is on. */
function HolidaySettings() {
  const { season, decorations } = useHoliday();
  if (!season) return null;
  return (
    <section className="glass pad col" style={{ gap: 12 }}>
      <div className="row"><Icon name="snow" /><h2 className="grow">Holiday decorations</h2></div>
      <div className="small muted">Snow, fairy lights and a hat on the logo until early January. The editor always stays plain so your footage looks true. Saved on this device.</div>
      <div className="seg-toggle" role="group" aria-label="Holiday decorations">
        <button className={decorations ? "on" : ""} aria-pressed={decorations} onClick={() => setDecorations(true)}>On</button>
        <button className={!decorations ? "on" : ""} aria-pressed={!decorations} onClick={() => setDecorations(false)}>Off</button>
      </div>
    </section>
  );
}

/** Lifecycle emails, one switch per kind (the server also honours one-click unsubscribe links). No push, no spam. */
function EmailSettings() {
  const { me, setMe, toast } = useApp();
  const [busy, setBusy] = useState<string | null>(null);
  const emails = me?.settings?.emails ?? [];
  if (!me || !emails.length) return null;
  const flip = async (id: string, on: boolean) => {
    setBusy(id);
    try {
      const r = await api<{ user: Me }>("/api/settings", { method: "PATCH", body: { emails: { [id]: on } } });
      setMe({ ...me, ...r.user });
    } catch (e: any) {
      toast(e.message, "error");
    } finally {
      setBusy(null);
    }
  };
  return (
    <section className="glass pad col" style={{ gap: 10 }} id="emails">
      <div className="row"><Icon name="send" /><h2 className="grow">Emails</h2></div>
      <div className="small muted">A few useful emails to {me.email}. Switch off any you don't want. Sign-in codes always arrive.</div>
      <div className="email-prefs">
        {emails.map((e) => (
          <label key={e.id} className="email-pref">
            <input type="checkbox" checked={e.on} disabled={busy === e.id} onChange={(ev) => flip(e.id, ev.target.checked)} />
            <span className="grow"><b>{e.label}</b><span className="tiny faint">{e.about}</span></span>
          </label>
        ))}
      </div>
    </section>
  );
}

type PubAccount = { id: string; platform: string; name: string; label: string };
const PUB_RESULT: Record<string, [string, "ok" | "error"]> = {
  connected: ["Account connected", "ok"], denied: ["You didn't allow access, so nothing was connected.", "error"],
  expired: ["That took too long. Try connecting again.", "error"], failed: ["We couldn't connect that account. Try again.", "error"],
  limit: ["Your plan's account limit for that platform is reached.", "error"], off: ["Posting there isn't available yet.", "error"],
};

/** Accounts SEKT can post to (publish.py). Hidden until at least one platform is switched on. */
function Publishing() {
  const { toast } = useApp();
  const [d, setD] = useState<{ platforms: { id: string; label: string }[]; accounts: PubAccount[]; limits: { accounts_per_platform: number; schedule: boolean } } | null>(null);
  const load = () => api<NonNullable<typeof d>>("/api/publish/accounts").then(setD).catch(() => setD(null));
  useEffect(() => {
    load();
    const q = new URLSearchParams(window.location.search);
    const r = q.get("publish");
    if (r && PUB_RESULT[r]) {
      toast(...PUB_RESULT[r]);
      window.history.replaceState(null, "", window.location.pathname + "#publishing");
      document.getElementById("publishing")?.scrollIntoView({ block: "start" });
    }
  }, []); // eslint-disable-line react-hooks/exhaustive-deps
  if (!d || !d.platforms.length) return null;
  const connect = async (platform: string) => {
    try { window.location.href = (await api<{ url: string }>(`/api/publish/connect/${platform}`, { method: "POST" })).url; }
    catch (e: any) { toast(e.message, "error"); }
  };
  const remove = async (a: PubAccount) => {
    if (!window.confirm(`Disconnect ${a.name} (${a.label})? Posts scheduled to it are canceled.`)) return;
    try { await api(`/api/publish/accounts/${a.id}`, { method: "DELETE" }); toast("Disconnected", "ok"); load(); }
    catch (e: any) { toast(e.message, "error"); }
  };
  return (
    <section className="glass pad col" style={{ gap: 12 }} id="publishing">
      <div className="row"><Icon name="upload" /><h2 className="grow">Posting</h2></div>
      <div className="small muted">Connect your accounts, then post a finished export from its <b>Post it</b> button. {d.limits.accounts_per_platform > 1 ? `Up to ${d.limits.accounts_per_platform} accounts per platform, and you can schedule.` : <>One account per platform. <Link to="/pricing">Creator and Pro</Link> connect 5 and schedule posts.</>}</div>
      {d.platforms.map((p) => {
        const mine = d.accounts.filter((a) => a.platform === p.id);
        return (
          <div key={p.id} className="col" style={{ gap: 6 }}>
            {mine.map((a) => (
              <div key={a.id} className="row" style={{ gap: 8 }}>
                <span className="grow ellipsis"><b>{a.name}</b> <span className="tiny faint">{a.label}</span></span>
                <button className="btn sm ghost" onClick={() => remove(a)}>Disconnect</button>
              </div>
            ))}
            {mine.length < d.limits.accounts_per_platform && <button className="btn sm" style={{ alignSelf: "flex-start" }} onClick={() => connect(p.id)}><Icon name="plus" size={13} /> Connect {p.label}{mine.length ? " (another)" : ""}</button>}
          </div>
        );
      })}
    </section>
  );
}
