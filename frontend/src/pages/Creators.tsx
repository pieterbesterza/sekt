import { useEffect, useState, type FormEvent } from "react";
import { Link, useLocation } from "react-router-dom";
import { api } from "../api";
import { useApp } from "../App";
import { Icon } from "../components/Icon";
import { useTitle } from "../title";
import { LandingFooter, LandingNav, PageBackdrop, useReveal } from "./Landing";
import "../landing/landing.css";

type Tier = { min: number; name: string; starter: number; reward: number; total: number };
type Program = { min_followers: number; platforms: string[]; tiers: Tier[] };
type Application = {
  status: "pending" | "approved" | "posted" | "completed" | "rejected"; platform: string; channel_url: string; followers: number;
  video_url?: string; starter_credits?: number; reward_credits?: number; created_at: string;
};

// shown straight away; the server's numbers (api/creators.py) replace them once loaded
const FALLBACK: Program = {
  min_followers: 1000, platforms: ["youtube", "tiktok", "instagram", "x", "twitch", "facebook", "other"],
  tiers: [{ min: 1000, name: "Growing", starter: 25, reward: 75, total: 100 }, { min: 10000, name: "Established", starter: 50, reward: 200, total: 250 },
    { min: 100000, name: "Large", starter: 100, reward: 400, total: 500 }],
};
const PLATFORM_NAMES: Record<string, string> = { youtube: "YouTube", tiktok: "TikTok", instagram: "Instagram", x: "X", twitch: "Twitch", facebook: "Facebook", other: "Somewhere else" };
const NEXT_KEY = "sekt-next"; // App sends a new account back here once it's set up

const STEPS = [
  ["Apply.", "Tell us where you post and the video you'd make. We read every application, usually within a few days."],
  ["Make it.", "Once you're in, the first AI edits land in your account. Edit your video with SEKT, your way."],
  ["Post it.", "Publish it, send us the link, and the rest of your AI edits follow once we've watched it."],
];

const RULES = [
  ["Who can apply?", "Anyone with at least 1,000 followers or subscribers on one platform, anywhere in the world. There's no upper limit: bigger channels get more AI edits."],
  ["What kind of video?", "Anything real: a tutorial, a before and after, a vlog edited with SEKT, an honest review. Show SEKT in use and put your SEKT invite link in the description."],
  ["Do I have to say it's sponsored?", "Yes. You're getting something of value, so label it as an ad or paid partnership the way your platform asks (for example #ad). It keeps you and your audience on the right side of the rules."],
  ["Does it have to be positive?", "No. Say what you honestly think. We only ask that what you say about SEKT is accurate."],
  ["How long does it stay up?", "Keep it public for at least 60 days. The AI edits are yours to keep and never expire."],
];

const n = (x: number) => x.toLocaleString("en-US");

export default function Creators() {
  useTitle("Creator program");
  useReveal();
  const [program, setProgram] = useState<Program>(FALLBACK);
  const loc = useLocation();
  useEffect(() => { api<Program>("/api/creators/program").then(setProgram).catch(() => {}); }, []);
  useEffect(() => {
    if (loc.hash === "#apply") requestAnimationFrame(() => document.getElementById("apply")?.scrollIntoView());
  }, [loc.hash]);
  const top = program.tiers[program.tiers.length - 1];

  return (
    <div className="public lp">
      <PageBackdrop />
      <LandingNav />
      <main>
        <section className="lp-uc-hero" aria-labelledby="cr-h">
          <div className="lp-uc-copy">
            <h1 id="cr-h">Make a video with SEKT. The edits are on us.</h1>
            <p className="lp-uc-lead">For creators with {n(program.min_followers)} followers or more. Show your audience how you edit with SEKT and get up to {n(top.total)} AI edits, yours to keep.</p>
            <div className="lp-actions">
              <a className="lp-btn primary" href="#apply">Apply</a>
              <a className="lp-btn" href="#how">How it works</a>
            </div>
            <p className="lp-note">Free to join. We review every application by hand.</p>
          </div>
          <figure className="lp-uc-media">
            <video src="/landing/edit-gym.mp4" poster="/landing/edit-gym.jpg" muted playsInline loop autoPlay preload="metadata" />
            <figcaption>A real SEKT edit</figcaption>
          </figure>
        </section>

        <section className="lp-does" aria-labelledby="cr-get">
          <h2 id="cr-get" data-reveal>The bigger your audience, the more you get.</h2>
          <dl className="lp-cr-tiers" data-reveal>
            {program.tiers.map((t) => (
              <div key={t.min}>
                <dt>{n(t.min)}+ followers</dt>
                <dd className="lp-cr-num">{n(t.total)}</dd>
                <dd>AI edits: {n(t.starter)} to make your video, {n(t.reward)} more once it's live.</dd>
              </div>
            ))}
          </dl>
        </section>

        <section id="how" className="lp-steps" aria-labelledby="cr-how-h">
          <h2 id="cr-how-h" data-reveal>How it works</h2>
          <div className="lp-steps-row">
            {STEPS.map(([t, d]) => <div key={t} data-reveal><h3>{t}</h3><p>{d}</p></div>)}
          </div>
        </section>

        <section className="lp-faq" aria-labelledby="cr-rules">
          <div className="lp-faq-row"><h2 id="cr-rules" className="lp-faq-q soft">The rules</h2><span /></div>
          {RULES.map(([q, a]) => (
            <div key={q} className="lp-faq-row" data-reveal><h3 className="lp-faq-q">{q}</h3><p>{a}</p></div>
          ))}
        </section>

        <Apply program={program} />
      </main>
      <LandingFooter />
    </div>
  );
}

function Apply({ program }: { program: Program }) {
  const { me, signedIn } = useApp();
  const ready = !!me && me.consent_ok && (!me.require_verified || me.email_verified);
  const [app, setApp] = useState<Application | null | undefined>(undefined);
  const load = () => api<{ application: Application | null }>("/api/creators/me").then((r) => setApp(r.application)).catch(() => setApp(null));
  useEffect(() => { if (ready) load(); }, [ready]);
  const remember = () => { try { sessionStorage.setItem(NEXT_KEY, "/creators#apply"); } catch { /* they can come back by hand */ } };

  let body;
  if (!signedIn || !me) {
    body = (
      <>
        <p className="lp-cr-lead">Applications go through your SEKT account, so your AI edits have somewhere to land. It takes a minute and it's free.</p>
        <div className="lp-actions">
          <Link className="lp-btn primary" to="/signup" onClick={remember}>Create a free account</Link>
          <Link className="lp-btn" to="/login" onClick={remember}>Sign in</Link>
        </div>
      </>
    );
  } else if (!ready) {
    body = (
      <>
        <p className="lp-cr-lead">Finish setting up your account first (confirm your email and accept the terms), then come back here.</p>
        <div className="lp-actions"><Link className="lp-btn primary" to="/" onClick={remember}>Finish setting up</Link></div>
      </>
    );
  } else if (app === undefined) {
    body = <p className="lp-cr-lead" aria-busy="true">Loading your application…</p>;
  } else if (app && app.status !== "rejected") {
    body = <Status app={app} reload={load} />;
  } else {
    body = (
      <>
        {app?.status === "rejected" && <p className="lp-cr-lead">We couldn't take you in last time. You're welcome to apply again 60 days after we replied.</p>}
        <ApplyForm program={program} name={me.name} onDone={load} />
      </>
    );
  }
  return (
    <section id="apply" className="lp-cr-apply" aria-labelledby="cr-apply-h">
      <h2 id="cr-apply-h">Apply</h2>
      {body}
    </section>
  );
}

function ApplyForm({ program, name, onDone }: { program: Program; name: string; onDone: () => void }) {
  const { toast } = useApp();
  const [f, setF] = useState({ platform: "tiktok", channel_url: "", followers: "", niche: "", country: "", other_links: "", idea: "", agree: false });
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState("");
  const set = (k: keyof typeof f) => (e: { target: { value: string } }) => setF((x) => ({ ...x, [k]: e.target.value }));
  const followers = Number(f.followers.replace(/[^\d]/g, "")) || 0;
  const tier = [...program.tiers].reverse().find((t) => followers >= t.min);
  const tooSmall = f.followers !== "" && followers < program.min_followers;

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    setErr("");
    let url = f.channel_url.trim();
    if (url && !/^https?:\/\//i.test(url)) url = `https://${url}`;
    setBusy(true);
    try {
      await api("/api/creators/apply", { body: { ...f, channel_url: url, followers, niche: f.niche.trim(), country: f.country.trim(), idea: f.idea.trim(), other_links: f.other_links.trim() } });
      toast("Application sent. We'll email you.", "ok");
      onDone();
    } catch (e: any) {
      setErr(e.message);
    } finally {
      setBusy(false);
    }
  };

  return (
    <form className="lp-cr-form" onSubmit={submit}>
      <p className="lp-cr-lead">Applying as <b>{name}</b>. We'll reply to your account email.</p>
      <div className="lp-cr-grid">
        <label className="lp-cr-field"><span>Where you post most</span>
          <select value={f.platform} onChange={set("platform")}>
            {program.platforms.map((p) => <option key={p} value={p}>{PLATFORM_NAMES[p] ?? p}</option>)}
          </select>
        </label>
        <label className="lp-cr-field"><span>Link to your channel or profile</span>
          <input type="text" inputMode="url" required maxLength={300} value={f.channel_url} onChange={set("channel_url")} placeholder="tiktok.com/@yourname" autoComplete="url" />
        </label>
        <label className="lp-cr-field"><span>Followers there</span>
          <input type="text" inputMode="numeric" required value={f.followers} onChange={set("followers")} placeholder="12,000" aria-describedby="cr-tier" aria-invalid={tooSmall} />
          <small id="cr-tier" className={tooSmall ? "bad" : ""} aria-live="polite">
            {tooSmall ? `The program starts at ${n(program.min_followers)} followers.` : tier ? `${n(tier.total)} AI edits at this size.` : " "}
          </small>
        </label>
        <label className="lp-cr-field"><span>What your content is about</span>
          <input type="text" required minLength={2} maxLength={120} value={f.niche} onChange={set("niche")} placeholder="Fitness, travel, cooking…" />
        </label>
        <label className="lp-cr-field"><span>Country</span>
          <input type="text" required minLength={2} maxLength={60} value={f.country} onChange={set("country")} autoComplete="country-name" />
        </label>
        <label className="lp-cr-field"><span>Other channels <i>(optional)</i></span>
          <input type="text" maxLength={600} value={f.other_links} onChange={set("other_links")} placeholder="Links, one after another" />
        </label>
        <label className="lp-cr-field wide"><span>The video you'd make</span>
          <textarea required minLength={20} maxLength={2000} rows={4} value={f.idea} onChange={set("idea")}
            placeholder="What it's about, roughly how long, and how SEKT shows up in it." />
        </label>
      </div>
      <label className="lp-cr-check">
        <input type="checkbox" checked={f.agree} onChange={(e) => setF((x) => ({ ...x, agree: e.target.checked }))} required />
        <span>I'll label the video as an ad or paid partnership, keep what I say about SEKT accurate, and keep it public for at least 60 days.</span>
      </label>
      {err && <p className="lp-cr-err" role="alert"><Icon name="alert" size={16} />{err}</p>}
      <button className="lp-btn primary" disabled={busy || tooSmall || !f.agree}>{busy ? <span className="spinner" /> : null}Send application</button>
    </form>
  );
}

function Status({ app, reload }: { app: Application; reload: () => void }) {
  const { toast } = useApp();
  const [url, setUrl] = useState(app.video_url ?? "");
  const [busy, setBusy] = useState(false);
  const send = async (e: FormEvent) => {
    e.preventDefault();
    let u = url.trim();
    if (u && !/^https?:\/\//i.test(u)) u = `https://${u}`;
    setBusy(true);
    try {
      await api("/api/creators/video", { body: { url: u } });
      toast("Thanks! We'll watch it and add the rest of your AI edits.", "ok");
      reload();
    } catch (e: any) {
      toast(e.message, "error");
    } finally {
      setBusy(false);
    }
  };
  const text = {
    pending: ["We've got your application.", "We review every one by hand and reply by email, usually within a few days."],
    approved: ["You're in.", `${n(app.starter_credits ?? 0)} AI edits are in your account. Make your video, post it, then send us the link below.`],
    posted: ["We've got your link.", "We'll watch it and add the rest of your AI edits, usually within a few days. You can update the link below."],
    completed: ["All done. Thank you!", `${n((app.starter_credits ?? 0) + (app.reward_credits ?? 0))} AI edits went into your account for this video.`],
    rejected: ["", ""],
  }[app.status];
  return (
    <div className="lp-cr-status">
      <p className="lp-cr-state"><Icon name={app.status === "completed" ? "check" : "clock"} size={22} />{text[0]}</p>
      <p className="lp-cr-lead">{text[1]}</p>
      {(app.status === "approved" || app.status === "posted") && (
        <form className="lp-cr-video" onSubmit={send}>
          <label className="lp-cr-field"><span>Link to your video</span>
            <input type="text" inputMode="url" required maxLength={300} value={url} onChange={(e) => setUrl(e.target.value)} placeholder="youtube.com/watch?v=…" />
          </label>
          <button className="lp-btn primary" disabled={busy || url.trim().length < 8}>{busy ? <span className="spinner" /> : null}{app.status === "posted" ? "Update link" : "Send link"}</button>
        </form>
      )}
      {app.status !== "pending" && <p className="lp-note">Your AI edits are in your <Link className="lp-link" to="/wallet">wallet</Link>.</p>}
    </div>
  );
}
