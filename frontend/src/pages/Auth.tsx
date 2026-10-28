import { useEffect, useState, type FormEvent } from "react";
import { Link } from "react-router-dom";
import { Footer, useApp } from "../App";
import { Icon } from "../components/Icon";
import Logo from "../components/Logo";
import { authError, emailSignIn, emailSignUp, googleSignIn, inAppBrowser, redirectResult, resetPassword } from "../firebase";
import { useTitle } from "../title";

export default function AuthPage({ mode }: { mode: "login" | "signup" | "reset" }) {
  useTitle(mode === "signup" ? "Start free" : mode === "reset" ? "Reset password" : "Sign in");
  const { toast } = useApp();
  // the landing page's closing form hands the address over in session storage (never in the URL)
  const [email, setEmail] = useState(() => { try { return sessionStorage.getItem("sekt-signup-email") || ""; } catch { return ""; } });
  const [password, setPassword] = useState("");
  const [name, setName] = useState("");
  const [err, setErr] = useState("");
  const [busy, setBusy] = useState(false);
  const [sent, setSent] = useState(false);

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    setErr("");
    setBusy(true);
    try {
      if (mode === "signup") {
        await emailSignUp(name.trim(), email.trim(), password);
        toast("Account created. We've emailed you a verification code.", "ok");
      } else if (mode === "login") {
        await emailSignIn(email.trim(), password);
      } else {
        await resetPassword(email.trim());
        setSent(true);
      }
    } catch (e: any) {
      setErr(authError(e));
    } finally {
      setBusy(false);
    }
  };

  const [googleBusy, setGoogleBusy] = useState(false);
  useEffect(() => {
    redirectResult.then((msg) => msg && setErr(msg)); // a failed redirect sign-in comes back here
  }, []);
  const google = async () => {
    setErr("");
    setGoogleBusy(true);
    try {
      await googleSignIn(); // on phones this leaves the page and comes back signed in
    } catch (e: any) {
      setErr(authError(e));
    } finally {
      setGoogleBusy(false);
    }
  };

  return (
    <div className="public">
      <div className="auth-wrap">
        <div className="auth-hero">
          <Link to="/" className="brand" style={{ padding: 0, marginBottom: 26 }}><Logo size={34} /> <span className="chip violet tiny">BETA</span></Link>
          <h1>Raw footage in.<br /><span className="gradient-text">Finished video out.</span></h1>
          <p style={{ marginTop: 16 }}>Upload your clips, say what you want in plain words, and refine it by chatting. No timeline skills needed.</p>
          <div style={{ marginTop: 26, maxWidth: 470 }}>
            {[
              ["wand", "Edit by prompt", "“Make a 60-second Short, best moments only, upbeat music, captions.”"],
              ["scissors", "Understands your footage", "Picks sharp, steady shots, removes ums and pauses, follows faces when it reframes."],
              ["undo", "Every edit is a version", "Undo, compare before and after, jump back to any version."],
            ].map(([ic, t, d]) => (
              <div key={t} className="auth-feature">
                <div className="ic"><Icon name={ic} /></div>
                <div><div style={{ fontWeight: 650 }}>{t}</div><div className="muted small">{d}</div></div>
              </div>
            ))}
          </div>
        </div>
        <form className="glass strong auth-card col" style={{ gap: 14 }} onSubmit={submit} aria-label={mode}>
          <div>
            <h2 style={{ fontSize: 22 }}>{mode === "login" ? "Welcome back" : mode === "signup" ? "Create your account" : "Reset your password"}</h2>
            <div className="muted small" style={{ marginTop: 4 }}>
              {mode === "login" ? "Sign in to your projects." : mode === "signup" ? "Free during the beta." : "We'll email you a reset link."}
            </div>
          </div>
          {mode !== "reset" && (
            <>
              {inAppBrowser ? (
                <div className="hint-box small"><Icon name="alert" size={16} /><div>Google sign-in doesn't work inside this app's built-in browser. Open <b>sektvideo.com</b> in Chrome or Safari (tap ⋯ → <i>Open in browser</i>), or use your email below.</div></div>
              ) : (
                <button type="button" className="btn google" onClick={google} disabled={googleBusy}>
                  {googleBusy ? <span className="spinner" /> : <GoogleG />} Continue with Google
                </button>
              )}
              <div className="divider"><span>or with email</span></div>
            </>
          )}
          {mode === "signup" && (
            <label className="field"><span>Name</span>
              <input className="input" value={name} onChange={(e) => setName(e.target.value)} autoComplete="name" maxLength={80} />
            </label>
          )}
          <label className="field"><span>Email</span>
            <input className="input" type="email" value={email} onChange={(e) => setEmail(e.target.value)} autoComplete="email" required />
          </label>
          {mode !== "reset" && (
            <label className="field"><span>Password</span>
              <input className="input" type="password" value={password} onChange={(e) => setPassword(e.target.value)}
                autoComplete={mode === "signup" ? "new-password" : "current-password"} required minLength={mode === "signup" ? 8 : 1} />
            </label>
          )}
          {err && <div className="err" role="alert">{err}</div>}
          <p className="tiny faint recaptcha-note">Protected by reCAPTCHA. Google's <a href="https://policies.google.com/privacy" target="_blank" rel="noreferrer">Privacy Policy</a> and <a href="https://policies.google.com/terms" target="_blank" rel="noreferrer">Terms</a> apply.</p>
          {sent && <div className="ok-box">If an account exists for that email, a reset link is on its way.</div>}
          <button className="btn primary" style={{ height: 44 }} disabled={busy}>
            {busy ? <span className="spinner" /> : mode === "login" ? "Sign in" : mode === "signup" ? "Create account" : "Send reset link"}
          </button>
          {mode === "signup" && (
            <div className="tiny faint">By creating an account you agree to the <Link to="/legal/terms">Terms of Use</Link> and confirm you've read the <Link to="/legal/privacy">Privacy Policy</Link>. You'll confirm both on the next screen.</div>
          )}
          <div className="muted small" style={{ textAlign: "center" }}>
            {mode === "login" ? <>New here? <Link to="/signup" className="link">Create an account</Link> · <Link to="/reset" className="link">Forgot password?</Link></>
              : <>Already have an account? <Link to="/login" className="link">Sign in</Link></>}
          </div>
          <div className="tiny faint" style={{ textAlign: "center" }}>Phone-number sign-in is coming after the beta.</div>
        </form>
      </div>
      <Footer />
    </div>
  );
}

function GoogleG() {
  return (
    <svg width="18" height="18" viewBox="0 0 48 48" aria-hidden="true">
      <path fill="#FFC107" d="M43.6 20.5H42V20H24v8h11.3C33.7 32.7 29.2 36 24 36c-6.6 0-12-5.4-12-12s5.4-12 12-12c3.1 0 5.8 1.2 7.9 3.1l5.7-5.7C34 6.1 29.3 4 24 4 12.9 4 4 12.9 4 24s8.9 20 20 20 20-8.9 20-20c0-1.3-.1-2.4-.4-3.5z" />
      <path fill="#FF3D00" d="m6.3 14.7 6.6 4.8C14.7 15.1 19 12 24 12c3.1 0 5.8 1.2 7.9 3.1l5.7-5.7C34 6.1 29.3 4 24 4 16.3 4 9.7 8.3 6.3 14.7z" />
      <path fill="#4CAF50" d="M24 44c5.2 0 9.9-2 13.4-5.2l-6.2-5.2C29.2 35.1 26.7 36 24 36c-5.2 0-9.6-3.3-11.3-8l-6.5 5C9.5 39.6 16.2 44 24 44z" />
      <path fill="#1976D2" d="M43.6 20.5H42V20H24v8h11.3c-.8 2.2-2.2 4.2-4.1 5.6l6.2 5.2C37 39.2 44 34 44 24c0-1.3-.1-2.4-.4-3.5z" />
    </svg>
  );
}
