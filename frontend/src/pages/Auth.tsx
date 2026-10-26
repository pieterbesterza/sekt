import { useState, type FormEvent } from "react";
import { Link, useLocation, useNavigate } from "react-router-dom";
import { api } from "../api";
import { useApp, type User } from "../App";
import { Icon } from "../components/Icon";

export default function AuthPage({ mode }: { mode: "login" | "signup" }) {
  const { setUser } = useApp();
  const nav = useNavigate();
  const loc = useLocation() as { state?: { from?: string } };
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [name, setName] = useState("");
  const [err, setErr] = useState("");
  const [busy, setBusy] = useState(false);

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    setErr("");
    setBusy(true);
    try {
      const r = await api<{ user: User }>(`/api/auth/${mode}`, {
        body: mode === "signup" ? { email, password, name } : { email, password },
      });
      setUser(r.user);
      nav(loc.state?.from || "/");
    } catch (e: any) {
      setErr(e.message);
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="auth-wrap">
      <div className="auth-hero">
        <div className="brand" style={{ padding: 0, marginBottom: 26 }}>
          <img src="/favicon.svg" alt="" /> Cutline <span className="chip violet tiny">BETA</span>
        </div>
        <h1>Raw footage in.<br /><span className="gradient-text">Finished video out.</span></h1>
        <p style={{ marginTop: 16 }}>Upload your clips, say what you want in plain words, and refine it by chatting. No timeline skills needed.</p>
        <div style={{ marginTop: 26, maxWidth: 470 }}>
          {[
            ["wand", "Edit by prompt", "“Make a 60-second Short, best moments only, upbeat music, captions.”"],
            ["scissors", "Understands your footage", "Finds the sharp, steady shots, removes ums and pauses, follows faces when it reframes."],
            ["undo", "Every edit is a version", "Undo, compare before/after, and jump back to any version."],
          ].map(([ic, t, d]) => (
            <div key={t} className="auth-feature">
              <div className="ic"><Icon name={ic} /></div>
              <div><div style={{ fontWeight: 650 }}>{t}</div><div className="muted small">{d}</div></div>
            </div>
          ))}
        </div>
      </div>
      <form className="glass strong auth-card col" style={{ gap: 14 }} onSubmit={submit}>
        <div>
          <h2 style={{ fontSize: 22 }}>{mode === "login" ? "Welcome back" : "Create your account"}</h2>
          <div className="muted small" style={{ marginTop: 4 }}>
            {mode === "login" ? "Log in to your projects." : "Free during the beta. Accounts live on this machine."}
          </div>
        </div>
        {mode === "signup" && (
          <input className="input" placeholder="Your name" value={name} onChange={(e) => setName(e.target.value)} autoComplete="name" />
        )}
        <input className="input" type="email" placeholder="Email" value={email} onChange={(e) => setEmail(e.target.value)} autoComplete="email" required />
        <input className="input" type="password" placeholder={mode === "signup" ? "Password (8+ characters)" : "Password"} value={password}
          onChange={(e) => setPassword(e.target.value)} autoComplete={mode === "signup" ? "new-password" : "current-password"} required minLength={mode === "signup" ? 8 : 1} />
        {err && <div className="err">{err}</div>}
        <button className="btn primary" style={{ height: 44 }} disabled={busy}>
          {busy ? <span className="spinner" /> : mode === "login" ? "Log in" : "Create account"}
        </button>
        <div className="muted small" style={{ textAlign: "center" }}>
          {mode === "login" ? <>New here? <Link to="/signup" className="gradient-text" style={{ fontWeight: 650 }}>Create an account</Link></>
            : <>Already have an account? <Link to="/login" className="gradient-text" style={{ fontWeight: 650 }}>Log in</Link></>}
        </div>
      </form>
    </div>
  );
}
