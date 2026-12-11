import { useEffect, useMemo, useRef, useState, type FormEvent } from "react";
import { Link, useNavigate } from "react-router-dom";
import { Footer } from "../App";
import { BRAND, COMMUNITY } from "../config";
import { Icon } from "../components/Icon";
import Logo from "../components/Logo";
import { MobileMenu } from "../components/MobileMenu";
import Hero, { CLIPS } from "../landing/Hero";
import { readRequest } from "../landing/plan";
import { startBackdrop } from "../landing/backdrop";
import { useTitle } from "../title";
import { USE_CASES } from "../landing/useCases";
import { FREE_TOOLS } from "../landing/tools";
import { AUTH_EVENT, stashStart } from "../start";
import "../landing/landing.css";

const VIDEO_RE = /\.(mp4|mov|webm|m4v|avi|mkv|m2ts|3gp)$/i;
const isVideo = (f: File) => f.type.startsWith("video/") || VIDEO_RE.test(f.name);

const EXAMPLE = "30-second vertical, best moments, upbeat music";

const STEPS = [
  ["Upload.", "Drop in every clip you filmed, as it is. No trimming, no sorting."],
  ["Describe.", "Say what you want in your own words: length, shape, music, captions."],
  ["Export.", "Get it back cut, captioned and on the beat, sized for every platform."],
];

const BENEFITS = [
  ["Keeps the best shots", "Finds what's sharp, steady and well lit, and opens on the strongest moment."],
  ["Cuts on the beat", "Royalty-free music or your own, with cuts on the beat and the music down under speech."],
  ["Captions that pop", "Word-by-word captions, placed clear of the TikTok and Reels buttons."],
  ["Explains every edit", "A short note of what changed after every request, and one-click undo."],
];

const FAQ = [
  ["Who owns my videos?", "You do. We only process your footage to edit it for you. We don't sell it, advertise with it or train AI on it. Original uploads are deleted after 7 days on the free plan."],
  ["Do I need editing skills?", "No. You describe what you want and SEKT makes the cuts, picks the music and adds the captions. A timeline is there when you want to adjust something by hand."],
  ["What does an AI edit cost?", "Each request SEKT edits for you uses one credit. Quick changes like vertical, captions, warmer or undo are instant and free. The free plan comes with 5 AI edits to try."],
  ["Which platforms can I export for?", "TikTok, YouTube Shorts, Instagram Reels, YouTube in 1080p, square and 4:5 portrait, each at the right shape and loudness. One click exports them all."],
];

/** Enter elements once as they scroll into view (content stays visible if script or observers fail). */
export function useReveal() {
  useEffect(() => {
    if (matchMedia("(prefers-reduced-motion: reduce)").matches || !("IntersectionObserver" in window)) return;
    const els = Array.from(document.querySelectorAll<HTMLElement>(".lp [data-reveal]"));
    els.forEach((el) => el.classList.add("lp-pre"));
    const io = new IntersectionObserver((entries) => {
      for (const e of entries) if (e.isIntersecting) { e.target.classList.remove("lp-pre"); io.unobserve(e.target); }
    }, { rootMargin: "0px 0px -12% 0px" });
    els.forEach((el) => io.observe(el));
    return () => io.disconnect();
  }, []);
}

export function TryIt({ initial = EXAMPLE }: { initial?: string }) {
  const [text, setText] = useState(initial);
  const plan = useMemo(() => readRequest(text), [text]);
  const input = useRef<HTMLTextAreaElement>(null);
  const file = useRef<HTMLInputElement>(null);
  const [drag, setDrag] = useState(false);
  // the prompt wraps instead of truncating; grow the box to its text
  useEffect(() => { const el = input.current; if (el) { el.style.height = "auto"; el.style.height = `${el.scrollHeight}px`; } }, [text]);

  // the visitor picks clips with no account: we stash them (durably) with their prompt and open sign-up. Once the
  // account is set up, their first project opens with these clips uploading and this prompt ready (see start.ts).
  const take = async (list: FileList | null) => {
    setDrag(false);
    const clips = Array.from(list ?? []).filter(isVideo);
    if (!clips.length) return;
    await stashStart(clips, text.trim());
    window.dispatchEvent(new CustomEvent(AUTH_EVENT));
  };

  return (
    <section id="try" className="lp-try" aria-labelledby="try-h"
      onDragOver={(e) => { if (e.dataTransfer.types.includes("Files")) { e.preventDefault(); setDrag(true); } }}
      onDragLeave={(e) => { if (!e.currentTarget.contains(e.relatedTarget as Node)) setDrag(false); }}
      onDrop={(e) => { if (e.dataTransfer.types.includes("Files")) { e.preventDefault(); take(e.dataTransfer.files); } }}>
      <h2 id="try-h" className="lp-sr">Try a prompt</h2>
      <label className="lp-prompt" data-ui data-reveal>
        <span className="lp-sr">Describe your video</span>
        <textarea ref={input} rows={1} value={text} maxLength={140} spellCheck={false}
          onChange={(e) => setText(e.target.value.replace(/\n/g, " "))}
          onKeyDown={(e) => { if (e.key === "Enter") e.preventDefault(); }} />
      </label>
      <div className={`lp-drop ${drag ? "on" : ""}`} data-ui data-reveal>
        <input ref={file} type="file" accept="video/*" multiple hidden
          onChange={(e) => { take(e.target.files); e.target.value = ""; }} />
        <button type="button" className="lp-btn primary" onClick={() => file.current?.click()}>
          <Icon name="upload" size={18} /> Upload your clips
        </button>
        <span className="lp-drop-note">{drag ? "Drop your clips to start" : "Drag clips here, or browse. No account needed to start — we'll make this video."}</span>
      </div>
      <div className="lp-try-body">
        <div className="lp-answer" data-ui data-reveal aria-live="polite">
          <div className="lp-msg">
            <span className="lp-mark"><Icon name="sparkles" size={14} /></span>
            <div>
              <b>Here's what I'd do with your clips</b>
              {plan.lines.length ? (
                <ul>{plan.lines.map((l) => <li key={l}><Icon name="check" size={14} />{l}</li>)}</ul>
              ) : (
                <p className="lp-quiet">Tell me the length, the shape, the music, captions or a look, in any words.</p>
              )}
              <span className="lp-cost">{plan.lines.length ? "1 credit · about a minute" : " "}</span>
            </div>
          </div>
        </div>
        <figure className="lp-shape" data-reveal>
          <div className="lp-frame" data-aspect={plan.aspect}>
            <video src="/landing/edit-city.mp4" poster="/landing/edit-city.jpg" muted playsInline loop autoPlay preload="none" />
          </div>
          <figcaption><span className="tc">{plan.aspect}</span> A real SEKT edit, reframed to the shape you ask for</figcaption>
        </figure>
      </div>
    </section>
  );
}

export function CloseForm() {
  const nav = useNavigate();
  const [email, setEmail] = useState("");
  const submit = (e: FormEvent) => {
    e.preventDefault();
    try { sessionStorage.setItem("sekt-signup-email", email.trim()); } catch { /* the form still works */ }
    nav("/signup");
  };
  return (
    <section className="lp-close" aria-labelledby="close-h">
      <h2 id="close-h" className="lp-sr">Start free</h2>
      <form className="lp-close-line" onSubmit={submit} data-reveal>
        <span>Start with</span>
        <label className="lp-blank"><span className="lp-sr">Your email</span>
          <input type="email" required placeholder="your email" value={email} onChange={(e) => setEmail(e.target.value)} autoComplete="email" />
        </label>
        <button type="submit">free.</button>
      </form>
      <p className="lp-close-note" data-reveal>Next you'll pick a password or continue with Google. 5 AI edits are on us.</p>
    </section>
  );
}

/** The darkroom behind the whole page (a fixed WebGL canvas; plain black if WebGL is missing). */
export function PageBackdrop() {
  const ref = useRef<HTMLCanvasElement>(null);
  useEffect(() => ref.current ? startBackdrop(ref.current, matchMedia("(prefers-reduced-motion: reduce)").matches) : undefined, []);
  return <canvas ref={ref} className="lp-bg" aria-hidden="true" />;
}

export function HowItWorks() {
  return (
    <section id="how" className="lp-steps" aria-labelledby="how-h">
          <h2 id="how-h" data-reveal>How it works</h2>
          <div className="lp-steps-row">
            {STEPS.map(([t, d]) => <div key={t} data-reveal><h3>{t}</h3><p>{d}</p></div>)}
          </div>
        </section>
  );
}

export function LandingNav() {
  return (
    <header className="lp-nav">
        <Link to="/" className="lp-brand" aria-label="SEKT home"><Logo size={30} /></Link>
        <nav>
          <a href="#try">Try it</a>
          <a href="#how">How it works</a>
          <Link to="/pricing">Pricing</Link>
          <Link to="/login">Sign in</Link>
        </nav>
        <Link className="lp-btn primary sm" to="/signup">Start free</Link>
        <span className="lp-burger">
          <MobileMenu label="Site navigation" items={[
            { to: "#try", label: "Try it", hash: true },
            { to: "#how", label: "How it works", hash: true },
            { to: "/pricing", label: "Pricing" },
            { to: "/creators", label: "Creator program" },
            { to: "/support", label: "Support" },
          ]} footer={<>
            <Link className="btn primary mmenu-cta" to="/signup">Start free</Link>
            <Link className="btn mmenu-cta" to="/login">Sign in</Link>
          </>} />
        </span>
      </header>
  );
}

export function LandingFooter() {
  return (
      <footer className="lp-foot">
        <div className="lp-foot-top">
          <p>SEKT is an AI video editor for short-form creators: raw clips in, finished TikToks, Shorts and Reels out.</p>
          <p>{COMMUNITY.youtube && <a href={COMMUNITY.youtube} target="_blank" rel="noopener noreferrer">YouTube</a>}
            {COMMUNITY.instagram && <a href={COMMUNITY.instagram} target="_blank" rel="noopener noreferrer">Instagram</a>}
            {COMMUNITY.reddit && <a href={COMMUNITY.reddit} target="_blank" rel="noopener noreferrer">Reddit</a>}
            <Link to="/creators">Creator program</Link>
            <Link to="/support">Support</Link></p>
          <a href="#top" onClick={(e) => { e.preventDefault(); scrollTo({ top: 0, behavior: "smooth" }); }}>Back to top</a>
        </div>
        <a className="lp-foot-mail" href={`mailto:${BRAND.support}`}>{BRAND.support.split("@")[0]}<wbr />@{BRAND.support.split("@")[1]}</a>
        <nav className="lp-foot-for" aria-label="SEKT for">
          <span>SEKT for</span>
          {USE_CASES.map((u) => <Link key={u.slug} to={`/for/${u.slug}`}>{u.short}</Link>)}
        </nav>
        <nav className="lp-foot-for" aria-label="Free tools">
          <span>Free tools</span>
          {FREE_TOOLS.map((t) => <Link key={t.slug} to={`/tools/${t.slug}`}>{t.short}</Link>)}
        </nav>
        <p className="lp-foot-credit">Footage in the demos: clips from Pexels, edited by SEKT. {CLIPS.length} stills, 2 finished edits.</p>
        <Footer />
      </footer>
  );
}

export default function Landing() {
  useTitle("");
  useReveal();
  return (
    <div className="public lp">
      <PageBackdrop />
      <LandingNav />
      <main>
        <Hero />
        <TryIt />
        <HowItWorks />

        <section className="lp-does" aria-labelledby="does-h">
          <h2 id="does-h" data-reveal>Edits like you would, if you had the time.</h2>
          <dl className="lp-does-list" data-reveal>
            {BENEFITS.map(([t, d]) => <div key={t}><dt>{t}</dt><dd>{d}</dd></div>)}
          </dl>
        </section>

        <section className="lp-price" aria-labelledby="price-h">
          <h2 id="price-h" data-reveal>Start free. Creator is <span className="lp-price-tag">$15</span> a month.</h2>
          <div className="lp-price-foot" data-reveal>
            <p>The free plan comes with 5 AI edits, unlimited instant edits and 15 minutes of footage a day. Creator adds 150 AI edits a month, 25 GB of storage and clips up to 30 minutes.</p>
            <div className="lp-price-act">
              <Link className="lp-btn primary" to="/signup">Start free</Link>
              <Link className="lp-link" to="/pricing">Compare plans</Link>
            </div>
          </div>
        </section>

        <section className="lp-faq" aria-labelledby="faq-h">
          <div className="lp-faq-row"><h2 id="faq-h" className="lp-faq-q soft">Questions</h2><span /></div>
          {FAQ.map(([q, a]) => (
            <div key={q} className="lp-faq-row" data-reveal><h3 className="lp-faq-q">{q}</h3><p>{a}</p></div>
          ))}
        </section>

        <CloseForm />
      </main>

      <LandingFooter />
    </div>
  );
}
