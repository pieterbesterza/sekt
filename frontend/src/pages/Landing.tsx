import { Link } from "react-router-dom";
import { Footer } from "../App";
import { Icon } from "../components/Icon";
import Logo from "../components/Logo";
import { useTitle } from "../title";

const STEPS = [
  ["upload", "1. Drop in your raw clips", "Phone videos, vlogs, talking heads, events. SEKT watches everything: it finds the sharp, steady, well-lit shots, transcribes the speech and spots the faces."],
  ["wand", "2. Say what you want", "“Make a 45-second vertical video, best shots only, upbeat music cut to the beat, a title at the start.”"],
  ["sparkles", "3. Refine by chatting", "“Shorter.” “Swap the second clip.” “Warmer colours.” “Undo.” Every change is a new version you can compare and roll back."],
  ["download", "4. Export for any platform", "YouTube, Shorts, TikTok, Reels and square, at the right shape and loudness, with captions burned in."],
];

const FEATURES = [
  ["scissors", "Removes ums and pauses", "Cut filler words and dead air from talking-head videos in one sentence."],
  ["eye", "Reframes around faces", "Turns landscape into vertical and keeps the subject in frame."],
  ["music", "Music on the beat", "Royalty-free tracks with cuts timed to the beat, ducked under speech."],
  ["layers", "Captions that pop", "Five caption styles with word-by-word highlights, placed clear of platform buttons."],
  ["undo", "Explains every edit", "A “What I changed” note after each prompt, and one-click undo."],
  ["cpu", "Instant edits, free", "Vertical, captions, trims, colour and undo work instantly on the free plan."],
];

export default function Landing() {
  useTitle("");
  return (
    <div className="public">
      <header className="public-nav">
        <Logo size={30} />
        <span className="chip violet tiny">BETA</span>
        <div className="grow" />
        <Link className="btn sm ghost" to="/pricing">Pricing</Link>
        <Link className="btn sm ghost" to="/login">Sign in</Link>
        <Link className="btn sm primary" to="/signup">Start free</Link>
      </header>
      <main className="landing">
        <section className="hero">
          <span className="chip cyan">AI video editor · free beta</span>
          <h1>Raw footage in.<br /><span className="gradient-text">Finished video out.</span></h1>
          <p>Upload your clips, describe the video you want in plain words, and keep refining it by chatting. No timeline skills needed.</p>
          <div className="row wrap" style={{ justifyContent: "center", marginTop: 26 }}>
            <Link className="btn primary lg" to="/signup">Create a free account</Link>
            <a className="btn lg" href="#how">See how it works</a>
          </div>
          <div className="hero-demo glass strong" aria-hidden="true">
            <div className="demo-chat">
              <div className="msg user">Make a 45-second vertical video from these, best shots only, upbeat music cut to the beat.</div>
              <div className="msg assistant">
                <span className="mark"><Icon name="sparkles" size={13} /></span>
                <div className="body">I opened on the cliff jump because it's the most striking shot, then built a 45-second vertical edit from your 8 clips. I dropped the dark, shaky beach shot and cut on the beat of “Sunny Drive”.
                  <details className="changes" open>
                    <summary><span className="vtag">v1</span><span>3 changes</span></summary>
                    <ul><li>Built a 0:45.0 edit from 14 shots across 7 clips</li><li>Reframed to vertical 9:16 (following the subject)</li><li>Music: “Sunny Drive”, cut to the beat</li></ul>
                  </details>
                </div>
              </div>
              <div className="msg user">Shorter, 30 seconds, and add captions.</div>
            </div>
            <div className="demo-phone"><div className="demo-screen"><span>9:16</span></div></div>
          </div>
        </section>

        <section id="how" className="section">
          <h2>How it works</h2>
          <div className="steps">
            {STEPS.map(([ic, t, d]) => (
              <div key={t} className="glass step"><div className="ic"><Icon name={ic} /></div><h3>{t}</h3><p className="muted small">{d}</p></div>
            ))}
          </div>
        </section>

        <section className="section">
          <h2>Built for people who'd rather not edit</h2>
          <div className="features">
            {FEATURES.map(([ic, t, d]) => (
              <div key={t} className="feature"><Icon name={ic} /><div><h3>{t}</h3><p className="muted small">{d}</p></div></div>
            ))}
          </div>
        </section>

        <section className="section">
          <div className="glass pricing">
            <div>
              <h2>Free during the beta</h2>
              <p className="muted">Instant edits are free while we're in beta, within fair-use limits (about 15 minutes of raw footage a day). AI editing, where you describe the video and SEKT cuts it, comes with Creator from $12 a month.</p>
            </div>
            <div className="col" style={{ gap: 8, alignItems: "stretch" }}>
              <Link className="btn primary lg" to="/signup">Start free</Link>
              <Link className="btn" to="/pricing">See plans</Link>
            </div>
          </div>
        </section>

        <section className="section faq">
          <h2>Questions</h2>
          {[
            ["Who owns my videos?", "You do. We only process your footage to edit it for you. We don't sell it, advertise with it or train AI on it. Original uploads are deleted after 7 days during the beta."],
            ["Do I need editing skills?", "No. You describe what you want; SEKT makes the cuts, picks the music and adds the captions. A timeline is there if you want to see what it did."],
            ["Is it really free?", "Yes. The free plan covers instant edits within fair-use limits. AI editing, where you describe the whole video and SEKT cuts it, comes with the Creator and Pro plans."],
            ["What can't I upload?", "Anything you don't have the rights to, or that breaks the law or our Acceptable Use Policy. See the Terms for details."],
          ].map(([q, a]) => (
            <details key={q} className="glass"><summary>{q}</summary><p className="muted">{a}</p></details>
          ))}
        </section>
      </main>
      <Footer />
    </div>
  );
}
