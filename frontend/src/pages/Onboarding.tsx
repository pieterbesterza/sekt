import { useState } from "react";
import { Link } from "react-router-dom";
import { api } from "../api";
import { Footer, useApp, type Me } from "../App";
import Logo from "../components/Logo";
import { logOut, refreshUser, resendVerification } from "../firebase";

export function VerifyEmail() {
  const { me, reloadMe, toast } = useApp();
  const [busy, setBusy] = useState(false);
  const check = async () => {
    setBusy(true);
    await refreshUser();
    const u = await reloadMe();
    setBusy(false);
    if (!u?.email_verified) toast("Not verified yet. Click the link in the email, then try again.", "error");
  };
  return (
    <div className="public center-page">
      <div className="glass strong gate">
        <Logo size={32} />
        <h1 style={{ marginTop: 18 }}>Check your inbox</h1>
        <p className="muted">We sent a verification link to <b>{me?.email}</b>. Click it, then come back here. Verification keeps fake and abusive accounts out.</p>
        <div className="row wrap" style={{ marginTop: 18 }}>
          <button className="btn primary" onClick={check} disabled={busy}>{busy ? <span className="spinner" /> : "I've verified my email"}</button>
          <button className="btn" onClick={async () => { await resendVerification(); toast("Sent again. Check your spam folder too.", "ok"); }}>Resend the email</button>
          <button className="btn ghost" onClick={() => logOut()}>Use a different account</button>
        </div>
      </div>
      <Footer />
    </div>
  );
}

export function Welcome() {
  const { me, setMe, toast } = useApp();
  const [age, setAge] = useState(false);
  const [terms, setTerms] = useState(false);
  const [privacy, setPrivacy] = useState(false);
  const [busy, setBusy] = useState(false);
  if (!me) return null;
  const accept = async () => {
    setBusy(true);
    try {
      const r = await api<{ user: Me }>("/api/consent", {
        body: { age_confirmed: age, accept_terms: terms, accept_privacy: privacy, terms_version: me.terms_version, privacy_version: me.privacy_version },
      });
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
          <label className="check"><input type="checkbox" checked={age} onChange={(e) => setAge(e.target.checked)} /> <span>I am <b>18 years or older</b>.</span></label>
          <label className="check"><input type="checkbox" checked={terms} onChange={(e) => setTerms(e.target.checked)} /> <span>I accept the <Link to="/legal/terms" target="_blank">Terms of Use</Link> and <Link to="/legal/acceptable-use" target="_blank">Acceptable Use Policy</Link> (version {me.terms_version}). I will only upload footage I have the rights to, with the consent of the people in it.</span></label>
          <label className="check"><input type="checkbox" checked={privacy} onChange={(e) => setPrivacy(e.target.checked)} /> <span>I have read the <Link to="/legal/privacy" target="_blank">Privacy Policy</Link> (version {me.privacy_version}).</span></label>
        </div>
        <div className="row" style={{ marginTop: 20 }}>
          <button className="btn primary" disabled={!(age && terms && privacy) || busy} onClick={accept}>{busy ? <span className="spinner" /> : "Continue"}</button>
          <button className="btn ghost" onClick={() => logOut()}>Sign out</button>
        </div>
      </div>
      <Footer />
    </div>
  );
}
