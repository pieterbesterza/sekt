import { useState, type FormEvent } from "react";
import { Link } from "react-router-dom";
import { authError, emailSignIn, emailSignUp, googleSignIn, inAppBrowser } from "../firebase";
import { Icon } from "./Icon";
import Modal from "./Modal";

/** The sign-in / sign-up popup the landing page shows when a visitor tries to make a video before they have an
 *  account. On success the app's gate flips and this modal unmounts as the page moves to verify / consent / editor,
 *  so it keeps its busy spinner rather than resetting. Clips they already picked are stashed (see start.ts) and wait
 *  for them wherever they finish signing up. */
export default function AuthModal({ onClose, note }: { onClose: () => void; note?: string }) {
  const [mode, setMode] = useState<"signup" | "login">("signup");
  const [name, setName] = useState("");
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [err, setErr] = useState("");
  const [busy, setBusy] = useState(false);
  const [gbusy, setGbusy] = useState(false);

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    setErr("");
    setBusy(true);
    try {
      if (mode === "signup") await emailSignUp(name.trim(), email.trim(), password);
      else await emailSignIn(email.trim(), password);
      // leave busy on: the gate flips and the page navigates away, unmounting this modal
    } catch (e: any) {
      setErr(authError(e));
      setBusy(false);
    }
  };

  const google = async () => {
    setErr("");
    setGbusy(true);
    try {
      await googleSignIn(); // on phones this leaves the page and comes back signed in
    } catch (e: any) {
      setErr(authError(e));
      setGbusy(false);
    }
  };

  return (
    <Modal onClose={onClose} label={mode === "signup" ? "Create your account" : "Sign in"}>
      <div className="col" style={{ gap: 14 }}>
        <div>
          <h2 style={{ fontSize: 22 }}>{mode === "signup" ? "Make your video" : "Welcome back"}</h2>
          <div className="muted small" style={{ marginTop: 4 }}>
            {note || (mode === "signup" ? "Create a free account to start editing. No card needed." : "Sign in to pick up where you left off.")}
          </div>
        </div>

        {inAppBrowser ? (
          <div className="hint-box small"><Icon name="alert" size={16} /><div>Google sign-in doesn't work inside this app's built-in browser. Open <b>sektvideo.com</b> in Chrome or Safari (tap ⋯ → <i>Open in browser</i>), or use your email below.</div></div>
        ) : (
          <button type="button" className="btn google" onClick={google} disabled={gbusy || busy}>
            {gbusy ? <span className="spinner" /> : <GoogleG />} Continue with Google
          </button>
        )}
        <div className="divider"><span>or with email</span></div>

        <form className="col" style={{ gap: 14 }} onSubmit={submit} aria-label={mode}>
          {mode === "signup" && (
            <label className="field"><span>Name</span>
              <input className="input" value={name} onChange={(e) => setName(e.target.value)} autoComplete="name" maxLength={80} />
            </label>
          )}
          <label className="field"><span>Email</span>
            <input className="input" type="email" value={email} onChange={(e) => setEmail(e.target.value)} autoComplete="email" required autoFocus />
          </label>
          <label className="field"><span>Password</span>
            <input className="input" type="password" value={password} onChange={(e) => setPassword(e.target.value)}
              autoComplete={mode === "signup" ? "new-password" : "current-password"} required minLength={mode === "signup" ? 8 : 1} />
          </label>
          {err && <div className="err" role="alert">{err}</div>}
          <p className="tiny faint recaptcha-note">Protected by reCAPTCHA. Google's <a href="https://policies.google.com/privacy" target="_blank" rel="noreferrer">Privacy Policy</a> and <a href="https://policies.google.com/terms" target="_blank" rel="noreferrer">Terms</a> apply.</p>
          <button className="btn primary" style={{ height: 44 }} disabled={busy || gbusy}>
            {busy ? <span className="spinner" /> : mode === "signup" ? "Create account & continue" : "Sign in"}
          </button>
        </form>

        {mode === "signup" && (
          <div className="tiny faint">By creating an account you agree to the <Link to="/legal/terms">Terms of Use</Link> and confirm you've read the <Link to="/legal/privacy">Privacy Policy</Link>. You'll confirm both on the next screen.</div>
        )}
        <div className="muted small" style={{ textAlign: "center" }}>
          {mode === "signup"
            ? <>Already have an account? <button type="button" className="link linkbtn" onClick={() => { setErr(""); setMode("login"); }}>Sign in</button></>
            : <>New here? <button type="button" className="link linkbtn" onClick={() => { setErr(""); setMode("signup"); }}>Create an account</button></>}
        </div>
      </div>
    </Modal>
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
