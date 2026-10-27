import { useEffect, useRef, useState } from "react";
import { Link } from "react-router-dom";
import { api } from "../api";
import { Footer, useApp, type Me } from "../App";
import { Icon } from "../components/Icon";
import Logo from "../components/Logo";
import { trackSignup } from "../consent";
import { logOut, refreshUser, sendVerificationLink } from "../firebase";

type SendResult = { sent: boolean; verified?: boolean; email?: string; retry_in?: number };

function SpamHint({ from }: { from: string }) {
  return (
    <div className="hint-box small">
      <Icon name="alert" size={16} />
      <div>
        <b>Can't find it?</b> Check your <b>spam or junk folder</b> (in Gmail, also look under Promotions and Updates).
        It comes from <span className="mono">{from}</span>. If it's in spam, mark it "Not spam" so our emails reach your inbox next time.
      </div>
    </div>
  );
}

export function VerifyEmail() {
  const { me } = useApp();
  if (!me) return null;
  return (
    <div className="public center-page">
      <div className="glass strong gate">
        <Logo size={32} />
        {me.verify_mode === "code" ? <CodeVerify me={me} /> : <LinkVerify me={me} />}
      </div>
      <Footer />
    </div>
  );
}

function CodeVerify({ me }: { me: Me }) {
  const { setMe, toast } = useApp();
  const [code, setCode] = useState("");
  const [busy, setBusy] = useState(false);
  const [wait, setWait] = useState(0);
  const [error, setError] = useState("");
  const started = useRef(false);

  const send = async (resend: boolean) => {
    try {
      const r = await api<SendResult>("/api/verify/send", { body: { resend } });
      setWait(r.retry_in ?? 45);
      if (resend) toast("New code sent. Check your spam folder too.", "ok");
    } catch (e: any) {
      toast(e.message, "error");
    }
  };
  useEffect(() => {
    if (started.current) return;
    started.current = true;
    send(false);
  }, []);
  useEffect(() => {
    if (wait <= 0) return;
    const t = setTimeout(() => setWait((w) => w - 1), 1000);
    return () => clearTimeout(t);
  }, [wait]);

  const check = async (value = code) => {
    if (value.length !== 6) return;
    setBusy(true);
    setError("");
    try {
      const r = await api<{ user: Me }>("/api/verify/check", { body: { code: value } });
      await refreshUser().catch(() => {}); // pick up email_verified in the Firebase token
      setMe(r.user);
      toast("Email verified.", "ok");
    } catch (e: any) {
      setError(e.message);
      setCode("");
    } finally {
      setBusy(false);
    }
  };

  return (
    <>
      <h1 style={{ marginTop: 18 }}>Enter your code</h1>
      <p className="muted">We emailed a 6-digit code to <b>{me.email}</b>. Enter it below to finish creating your account. The code expires in 15 minutes.</p>
      <form className="col" style={{ gap: 10, marginTop: 16 }} onSubmit={(e) => { e.preventDefault(); check(); }}>
        <input className="input code-input" inputMode="numeric" autoComplete="one-time-code" maxLength={6} autoFocus
          aria-label="6-digit verification code" placeholder="••••••" value={code}
          onChange={(e) => {
            const v = e.target.value.replace(/\D/g, "").slice(0, 6);
            setCode(v);
            setError("");
            if (v.length === 6) check(v);
          }} />
        {error && <div className="msg error small" role="alert">{error}</div>}
        <div className="row wrap">
          <button className="btn primary" type="submit" disabled={busy || code.length !== 6}>{busy ? <span className="spinner" /> : "Verify"}</button>
          <button className="btn" type="button" onClick={() => send(true)} disabled={wait > 0}>{wait > 0 ? `Send a new code (${wait}s)` : "Send a new code"}</button>
          <button className="btn ghost" type="button" onClick={() => logOut()}>Use a different account</button>
        </div>
      </form>
      <SpamHint from="no-reply@sektvideo.com" />
    </>
  );
}

function LinkVerify({ me }: { me: Me }) {
  const { reloadMe, toast } = useApp();
  const [busy, setBusy] = useState(false);
  useEffect(() => {
    const key = `sekt-verify-sent-${me.id}`;
    try {
      if (sessionStorage.getItem(key)) return;
      sessionStorage.setItem(key, "1");
    } catch { /* private mode: send anyway */ }
    sendVerificationLink().catch(() => {});
  }, [me.id]);
  // the link is often opened on another device or tab: keep checking quietly and move on once it's verified
  useEffect(() => {
    const t = window.setInterval(async () => {
      if (document.hidden) return;
      const u = await refreshUser().catch(() => null);
      if (u?.emailVerified) await reloadMe();
    }, 5000);
    return () => window.clearInterval(t);
  }, [reloadMe]);
  const check = async () => {
    setBusy(true);
    await refreshUser();
    const u = await reloadMe();
    setBusy(false);
    if (!u?.email_verified) toast("Not verified yet. Click the link in the email, then try again.", "error");
  };
  return (
    <>
      <h1 style={{ marginTop: 18 }}>Check your inbox</h1>
      <p className="muted">We sent a verification link to <b>{me.email}</b>. Click it, then come back here. You can't continue until your email is verified.</p>
      <div className="row wrap" style={{ marginTop: 18 }}>
        <button className="btn primary" onClick={check} disabled={busy}>{busy ? <span className="spinner" /> : "I've verified my email"}</button>
        <button className="btn" onClick={async () => { await sendVerificationLink(); toast("Sent again. Check your spam folder too.", "ok"); }}>Resend the email</button>
        <button className="btn ghost" onClick={() => logOut()}>Use a different account</button>
      </div>
      <SpamHint from="noreply@sekt-ai.firebaseapp.com" />
    </>
  );
}

export function Welcome() {
  const { me, setMe, toast } = useApp();
  const [terms, setTerms] = useState(false);
  const [privacy, setPrivacy] = useState(false);
  const [busy, setBusy] = useState(false);
  if (!me) return null;
  const accept = async () => {
    setBusy(true);
    try {
      const r = await api<{ user: Me; new_account?: boolean }>("/api/consent", {
        body: { accept_terms: terms, accept_privacy: privacy, terms_version: me.terms_version, privacy_version: me.privacy_version },
      });
      if (r.new_account) trackSignup(r.user.id); // Google Ads, only if cookies were accepted
      setMe(r.user);
      toast("Welcome to SEKT!", "ok");
    } catch (e: any) {
      toast(e.message, "error");
    } finally {
      setBusy(false);
    }
  };
  return (
    <div className="public center-page">
      <div className="glass strong gate">
        <Logo size={32} />
        <h1 style={{ marginTop: 18 }}>Welcome to SEKT</h1>
        <p className="muted">SEKT is in beta. Please confirm the following. We record your answers with the date and the version of each document.</p>
        <div className="col" style={{ gap: 12, marginTop: 14 }}>
          <label className="check"><input type="checkbox" checked={terms} onChange={(e) => setTerms(e.target.checked)} /> <span>I accept the <Link to="/legal/terms" target="_blank">Terms of Use</Link> and <Link to="/legal/acceptable-use" target="_blank">Acceptable Use Policy</Link> (version {me.terms_version}). I will only upload footage I have the rights to, with the consent of the people in it.</span></label>
          <label className="check"><input type="checkbox" checked={privacy} onChange={(e) => setPrivacy(e.target.checked)} /> <span>I have read the <Link to="/legal/privacy" target="_blank">Privacy Policy</Link> (version {me.privacy_version}).</span></label>
        </div>
        <div className="row" style={{ marginTop: 20 }}>
          <button className="btn primary" disabled={!(terms && privacy) || busy} onClick={accept}>{busy ? <span className="spinner" /> : "Continue"}</button>
          <button className="btn ghost" onClick={() => logOut()}>Sign out</button>
        </div>
      </div>
      <Footer />
    </div>
  );
}
