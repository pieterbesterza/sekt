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
import { Link } from "react-router-dom";
import { logOut } from "../firebase";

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

        <BillingSection />

        <BrandKit />

        {!isApp && <CookieSettings />}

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
