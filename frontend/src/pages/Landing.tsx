import { useEffect, useMemo, useRef, useState, type FormEvent } from "react";
import { Link, useNavigate } from "react-router-dom";
import { Footer } from "../App";
import { BRAND, COMMUNITY } from "../config";
import { Icon } from "../components/Icon";
import Logo from "../components/Logo";
import Hero, { CLIPS } from "../landing/Hero";
import { readRequest } from "../landing/plan";
import { startBackdrop } from "../landing/backdrop";
import { useTitle } from "../title";
import "../landing/landing.css";

const EXAMPLES = [
  "30-second vertical, best moments, upbeat music",
  "Cut the ums and pauses, add captions",
  "1-minute YouTube video, warm colour, a title",
];

const STAGES = [
  { name: "Upload", clause: "Drop in every clip." },
  { name: "Describe", clause: "Say what you want." },
  { name: "Edit", clause: "SEKT cuts it and explains." },
  { name: "Export", clause: "Export everywhere at once." },
];

const FIELDS = [
  { phrase: "Keeps the best shots.", text: "It watches every clip for what's sharp, steady and well lit, finds the faces and the strongest moment, and opens on it so nobody scrolls past.", tone: "accent" },
  { phrase: "Cuts on the beat.", text: "Pick a royalty-free track or upload your own. Every cut lands on the beat, and the music drops under anyone talking.", tone: "paper" },
  { phrase: "Captions that pop.", text: "Word-by-word captions in five styles, placed clear of the TikTok and Reels buttons. Fix a misheard word by clicking it.", tone: "surface" },
  { phrase: "Every edit explained.", text: "After each request you get a short note of what changed. Every change is a new version, so undo is always one click.", tone: "raised" },
];

const FAQ = [
  ["Who owns my videos?", "You do. We only process your footage to edit it for you. We don't sell it, advertise with it or train AI on it. Original uploads are deleted after 7 days on the free plan."],
  ["Do I need editing skills?", "No. You describe what you want and SEKT makes the cuts, picks the music and adds the captions. A timeline is there when you want to adjust something by hand."],
  ["What does an AI edit cost?", "Each request SEKT edits for you uses one credit. Quick changes like vertical, captions, warmer or undo are instant and free. The free plan comes with 5 AI edits to try."],
  ["Which platforms can I export for?", "TikTok, YouTube Shorts, Instagram Reels, YouTube in 1080p, square and 4:5 portrait, each at the right shape and loudness. One click exports them all."],
  ["What can't I upload?", "Anything you don't have the rights to, or that breaks the law or our Acceptable Use Policy. You confirm you have the rights before every upload."],
];

/** Enter elements once as they scroll into view (content stays visible if script or observers fail). */
function useReveal() {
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

function TryIt() {
  const [text, setText] = useState(EXAMPLES[0]);
  const plan = useMemo(() => readRequest(text), [text]);
  const input = useRef<HTMLTextAreaElement>(null);
  // the prompt wraps instead of truncating; grow the box to its text
  useEffect(() => { const el = input.current; if (el) { el.style.height = "auto"; el.style.height = `${el.scrollHeight}px`; } }, [text]);
  return (
    <section id="try" className="lp-try" aria-labelledby="try-h">
      <h2 id="try-h" className="lp-sr">Try a prompt</h2>
      <label className="lp-prompt" data-ui data-reveal>
        <span className="lp-sr">Describe your video</span>
        <textarea ref={input} rows={1} value={text} maxLength={140} spellCheck={false}
          onChange={(e) => setText(e.target.value.replace(/\n/g, " "))}
          onKeyDown={(e) => { if (e.key === "Enter") e.preventDefault(); }} />
      </label>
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
          <div className="lp-examples">
            {EXAMPLES.map((e) => (
              <button key={e} type="button" className={e === text ? "on" : ""} onClick={() => { setText(e); input.current?.focus(); }}>{e}</button>
            ))}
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

function StageView({ i }: { i: number }) {
  if (i === 0) return (
    <div className="lp-ui lp-ui-media" data-ui>
      <div className="lp-ui-head"><b>Footage</b><span className="tc">9 clips · 2:31</span></div>
      {[["c01", "gym-warmup.mp4", "0:14", "sharp"], ["c03", "pullups-side.mp4", "0:24", "dark"], ["c09", "bag-work.mp4", "0:27", "sharp"], ["c13", "city-rooftops.mp4", "0:10", "steady"], ["c16", "harbour-night.mp4", "0:32", "shaky"]].map(([c, n, d, f]) => (
        <div key={c} className="lp-ui-row">
          <img src={`/landing/clips/${c}.jpg`} alt="" />
          <span className="grow">{n}<small className="tc">{d}</small></span>
          <span className={`lp-chip ${f === "sharp" || f === "steady" ? "good" : "warn"}`}>{f}</span>
        </div>
      ))}
    </div>
  );
  if (i === 1) return (
    <div className="lp-ui lp-ui-compose" data-ui>
      <div className="lp-ui-bubble user">Make a 30-second vertical for TikTok, best moments only, upbeat music cut to the beat, pop captions.</div>
      <div className="lp-ui-input"><span>Shorter, and warmer colours…</span><span className="lp-send"><Icon name="send" size={14} /></span></div>
      <span className="lp-ui-meta">1 credit · Sonnet</span>
    </div>
  );
  if (i === 2) return (
    <div className="lp-ui lp-ui-reply" data-ui>
      <p>I opened on the bag work because it's the sharpest, most active shot, then built a 30-second vertical edit and cut on the beat. I left out the dark pull-up clip.</p>
      <div className="lp-ui-changes">
        <div className="lp-ui-ch-head"><span className="lp-v tc">v2</span>What I changed</div>
        <ul><li>Built a 0:30.0 edit from 11 shots across 6 clips</li><li>Reframed to vertical 9:16, following the subject</li><li>Music cut to the beat, ducked under speech</li><li>Pop captions, word by word</li></ul>
      </div>
      <span className="lp-ui-meta">Undo · Compare with v1</span>
    </div>
  );
  return (
    <div className="lp-ui lp-ui-export" data-ui>
      <div className="lp-ui-head"><b>Export v2</b><span className="tc">0:30</span></div>
      <div className="lp-ui-presets">
        {[["Every platform", "4 files", true], ["TikTok", "9:16 · 1080×1920"], ["YouTube Shorts", "9:16"], ["Instagram Reels", "9:16"], ["YouTube 1080p", "16:9 · 1920×1080"], ["Portrait 4:5", "1080×1350"]].map(([n, d, on]) => (
          <div key={n as string} className={`lp-ui-preset ${on ? "on" : ""}`}><b>{n}</b><small className="tc">{d}</small></div>
        ))}
      </div>
      <div className="lp-ui-progress"><span style={{ width: "68%" }} /><small className="tc">Rendering 68%</small></div>
    </div>
  );
}

function Stages() {
  const [i, setI] = useState(0);
  return (
    <section className="lp-stages" aria-labelledby="stages-h">
      <div className="lp-stage-text">
        <h2 id="stages-h" className="lp-stage-clause" key={i}>{STAGES[i].clause}</h2>
      </div>
      <div className="lp-stage-ui"><div className="lp-fade" key={i}><StageView i={i} /></div></div>
      <div className="lp-slider">
        <input type="range" min={0} max={3} step={1} value={i} onChange={(e) => setI(Number(e.target.value))}
          aria-label="How it works" aria-valuetext={`${STAGES[i].name}: ${STAGES[i].clause}`} />
        <div className="lp-stops">
          {STAGES.map((s, k) => <button key={s.name} type="button" className={k === i ? "on" : k < i ? "past" : ""} onClick={() => setI(k)}>{s.name}</button>)}
        </div>
      </div>
    </section>
  );
}

/** Each benefit carries a piece of the hero's world as its proof. */
function FieldProof({ k }: { k: number }) {
  if (k === 0) return (
    <div className="lp-proof lp-proof-pick" aria-hidden="true">
      {[["c09", "kept"], ["c04", "dropped"], ["c16", "kept"]].map(([c, s]) => (
        <figure key={c} className={s} data-label={s === "kept" ? "Kept" : "Dropped"}><img src={`/landing/clips/${c}.jpg`} alt="" loading="lazy" /></figure>
      ))}
    </div>
  );
  if (k === 1) return (
    <div className="lp-proof lp-proof-beat" aria-hidden="true">
      {Array.from({ length: 32 }, (_, i) => <i key={i} className={i % 8 === 0 ? "cut" : ""} style={{ height: `${28 + ((i * 37) % 61)}%` }} />)}
    </div>
  );
  if (k === 2) return (
    <p className="lp-proof lp-proof-caption" aria-hidden="true"><span>a video</span> <span>you'd</span> <b>actually</b> <span>post</span></p>
  );
  return (
    <div className="lp-proof lp-proof-note" aria-hidden="true" data-ui>
      <div className="lp-note-head"><span className="lp-v">v3</span><b>What I changed</b><span className="lp-note-undo">Undo</span></div>
      <ul><li>Shorter: 0:30 → 0:22</li><li>Warmer colour, a little brighter</li></ul>
    </div>
  );
}

function CloseForm() {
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
function PageBackdrop() {
  const ref = useRef<HTMLCanvasElement>(null);
  useEffect(() => ref.current ? startBackdrop(ref.current, matchMedia("(prefers-reduced-motion: reduce)").matches) : undefined, []);
  return <canvas ref={ref} className="lp-bg" aria-hidden="true" />;
}

export default function Landing() {
  useTitle("");
  useReveal();
  return (
    <div className="public lp">
      <PageBackdrop />
      <header className="lp-nav">
        <Link to="/" className="lp-brand" aria-label="SEKT home"><Logo size={30} /></Link>
        <nav>
          <a href="#try">Try it</a>
          <a href="#how">How it works</a>
          <Link to="/pricing">Pricing</Link>
          <Link to="/login">Sign in</Link>
        </nav>
        <Link className="lp-btn primary sm" to="/signup">Start free</Link>
      </header>
      <main>
        <Hero />
        <TryIt />
        <div id="how"><Stages /></div>

        <section className="lp-fields" aria-label="What SEKT does">
          {FIELDS.map((f, k) => (
            <div key={f.phrase} className={`lp-field ${f.tone} ${k % 2 ? "mirror" : ""}`}>
              <h2 className="lp-field-phrase" data-reveal>{f.phrase}</h2>
              <p className="lp-field-text" data-reveal>{f.text}</p>
              <FieldProof k={k} />
            </div>
          ))}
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

      <footer className="lp-foot">
        <div className="lp-foot-top">
          <p>SEKT is an AI video editor for short-form creators: raw clips in, finished TikToks, Shorts and Reels out.</p>
          <p>{COMMUNITY.youtube && <a href={COMMUNITY.youtube} target="_blank" rel="noopener noreferrer">YouTube</a>}
            {COMMUNITY.reddit && <a href={COMMUNITY.reddit} target="_blank" rel="noopener noreferrer">Reddit</a>}
            <Link to="/support">Support</Link></p>
          <a href="#top" onClick={(e) => { e.preventDefault(); scrollTo({ top: 0, behavior: "smooth" }); }}>Back to top</a>
        </div>
        <a className="lp-foot-mail" href={`mailto:${BRAND.support}`}>{BRAND.support.split("@")[0]}<wbr />@{BRAND.support.split("@")[1]}</a>
        <p className="lp-foot-credit">Footage in the demos: clips from Pexels, edited by SEKT. {CLIPS.length} stills, 2 finished edits.</p>
        <Footer />
      </footer>
    </div>
  );
}
