import { createContext, useCallback, useContext, useEffect, useState, type ReactNode } from "react";
import { Link, Navigate, Route, Routes, useLocation, useNavigate } from "react-router-dom";
import { api } from "./api";
import { Icon } from "./components/Icon";
import Logo from "./components/Logo";
import { LimitUpsell, SidebarUpsell } from "./components/Upsell";
import { BRAND } from "./config";
import { auth, logOut, onAuth, redirectResult } from "./firebase";
import { cookieChoice, initConsent, onCookieChoice, setCookieChoice } from "./consent";

initConsent();
import Admin from "./pages/Admin";
import AuthPage from "./pages/Auth";
import Dashboard from "./pages/Dashboard";
import Editor from "./pages/Editor";
import Landing from "./pages/Landing";
import { LegalPage, ReportPage, TakedownPage } from "./pages/Legal";
import NotFound from "./pages/NotFound";
import Pricing from "./pages/Pricing";
import WalletPage, { WalletChip } from "./wallet/Wallet";
import Support from "./pages/Support";
import Settings from "./pages/Settings";
import Status from "./pages/Status";
import Watch from "./pages/Watch";
import { VerifyEmail, Welcome } from "./pages/Onboarding";
import UseCase from "./pages/UseCase";
import Creators from "./pages/Creators";
import { claimReferral } from "./referral";

export type Me = {
  id: string; email: string; name: string; email_verified: boolean; is_admin: boolean; suspended: boolean;
  consent_ok: boolean; terms_version: string; privacy_version: string; require_verified: boolean;
  verify_mode: "code" | "link"; plan: string;
  settings: { model: string };
  ai_available: boolean; can_checkout: boolean;
  credits: { plan: number; free: number; topup: number; total: number; allowance: number; capacity: number; signup?: string | null } | null;
};
export type Model = { id: string; label: string; credits: number };

type Ctx = {
  me: Me | null; models: Model[]; signedIn: boolean; reloadMe: () => Promise<Me | null>; setMe: (m: Me | null) => void;
  toast: (text: string, kind?: "info" | "error" | "ok") => void;
};
const AppCtx = createContext<Ctx>(null as unknown as Ctx);
export const useApp = () => useContext(AppCtx);

type Toast = { id: number; text: string; kind: string };

export default function App() {
  const [signedIn, setSignedIn] = useState(false);
  const [me, setMe] = useState<Me | null>(null);
  const [models, setModels] = useState<Model[]>([]);
  const [ready, setReady] = useState(false);
  const [toasts, setToasts] = useState<Toast[]>([]);

  const [meError, setMeError] = useState("");
  const reloadMe = useCallback(async () => {
    try {
      // network blips and servers waking up are retried quietly before we show an error
      let r: { user: Me; models: Model[] } | null = null;
      for (let attempt = 0; ; attempt++) {
        try {
          r = await api<{ user: Me; models: Model[] }>("/api/me");
          break;
        } catch (e: any) {
          const transient = !e?.status || e.status >= 500;
          if (!transient || attempt >= 3) throw e;
          await new Promise((ok) => setTimeout(ok, 800 * 2 ** attempt));
        }
      }
      setMe(r.user);
      setModels(r.models);
      setMeError("");
      return r.user;
    } catch (e: any) {
      setMe(null);
      // signed in with Google/email but our server couldn't load the account: say so, don't bounce to sign-in
      setMeError(e?.status === 401 ? "" : e?.message || "Something went wrong.");
      return null;
    }
  }, []);

  useEffect(() => onAuth(async (u) => {
    // coming back from Google's redirect: wait for it to finish so we don't flash the signed-out page
    if (!u) await redirectResult;
    setSignedIn(!!(u ?? auth.currentUser));
    if (u ?? auth.currentUser) await reloadMe();
    else setMe(null);
    setReady(true);
  }), [reloadMe]);

  const toast = useCallback((text: string, kind: "info" | "error" | "ok" = "info") => {
    const id = Date.now() + Math.random();
    setToasts((t) => [...t, { id, text, kind }]);
    setTimeout(() => setToasts((t) => t.filter((x) => x.id !== id)), kind === "error" ? 6500 : 3500);
  }, []);

  const gateNow = !signedIn || !me ? "out" : (me.require_verified && !me.email_verified) ? "verify" : !me.consent_ok ? "consent" : "in";
  // an invite link this browser came in through: claimed once the account is fully set up
  useEffect(() => {
    if (gateNow !== "in") return;
    claimReferral().then((n) => { if (n) { toast(`Welcome! Your friend's invite added ${n} free AI edits.`, "ok"); reloadMe(); } });
  }, [gateNow, toast, reloadMe]);
  // a page that sent someone to sign up (the creator program) gets them back once the account is set up
  const navigate = useNavigate();
  useEffect(() => {
    if (gateNow !== "in") return;
    try {
      const next = sessionStorage.getItem("sekt-next");
      if (next?.startsWith("/")) { sessionStorage.removeItem("sekt-next"); navigate(next); }
    } catch { /* storage blocked: they land on the dashboard */ }
  }, [gateNow, navigate]);

  if (!ready) return <><Aurora /><div className="boot"><Logo size={40} /></div></>;
  if (signedIn && !me && meError) return <><Aurora /><AccountError message={meError} retry={reloadMe} /></>;
  const gate = !signedIn || !me ? "out" : (me.require_verified && !me.email_verified) ? "verify" : !me.consent_ok ? "consent" : "in";

  const app = (el: ReactNode) => gate === "in" ? el : <Navigate to={gate === "out" ? "/login" : gate === "verify" ? "/verify" : "/welcome"} replace />;
  return (
    <AppCtx.Provider value={{ me, models, signedIn, reloadMe, setMe, toast }}>
      <Aurora />
      <Routes>
        <Route path="/" element={gate === "in" ? <Shell><Dashboard view="home" /></Shell> : gate === "out" ? <Landing /> : app(null)} />
        <Route path="/login" element={gate === "out" ? <AuthPage mode="login" /> : <Navigate to="/" replace />} />
        <Route path="/signup" element={gate === "out" ? <AuthPage mode="signup" /> : <Navigate to="/" replace />} />
        <Route path="/reset" element={<AuthPage mode="reset" />} />
        <Route path="/verify" element={gate === "verify" ? <VerifyEmail /> : <Navigate to="/" replace />} />
        <Route path="/welcome" element={gate === "consent" ? <Welcome /> : <Navigate to="/" replace />} />
        <Route path="/p/:id" element={app(<Editor />)} />
        <Route path="/exports" element={app(<Shell><Dashboard view="exports" /></Shell>)} />
        <Route path="/settings" element={app(<Shell><Settings /></Shell>)} />
        <Route path="/wallet" element={app(<Shell><WalletPage /></Shell>)} />
        <Route path="/support" element={app(<Shell><Support /></Shell>)} />
        <Route path="/admin" element={app(me?.is_admin ? <Shell><Admin /></Shell> : <NotFound />)} />
        <Route path="/pricing" element={gate === "in" ? <Shell><Pricing /></Shell> : <Public><Pricing /></Public>} />
        <Route path="/legal/terms" element={<Public><LegalPage doc="terms" /></Public>} />
        <Route path="/legal/privacy" element={<Public><LegalPage doc="privacy" /></Public>} />
        <Route path="/legal/acceptable-use" element={<Public><LegalPage doc="aup" /></Public>} />
        <Route path="/legal/cookies" element={<Public><LegalPage doc="cookies" /></Public>} />
        <Route path="/legal/takedown" element={<Public><TakedownPage /></Public>} />
        <Route path="/report" element={<Public><ReportPage /></Public>} />
        <Route path="/status" element={<Public><Status /></Public>} />
        <Route path="/w/:token" element={<Public><Watch /></Public>} />
        <Route path="/for/:slug" element={<UseCase />} />
        <Route path="/creators" element={<Creators />} />
        <Route path="*" element={<Public><NotFound /></Public>} />
      </Routes>
      <StorageNotice />
      {gate === "in" && <LimitUpsell />}
      <div className="toast-wrap" role="status" aria-live="polite">
        {toasts.map((t) => (
          <div key={t.id} className={`glass strong toast ${t.kind === "error" ? "msg error" : ""}`}>
            <div className="row">
              <Icon name={t.kind === "error" ? "alert" : t.kind === "ok" ? "check" : "sparkles"} size={16} />
              <span>{t.text}</span>
            </div>
          </div>
        ))}
      </div>
    </AppCtx.Provider>
  );
}

function AccountError({ message, retry }: { message: string; retry: () => Promise<Me | null> }) {
  const [busy, setBusy] = useState(false);
  return (
    <div className="public center-page">
      <div className="glass strong gate">
        <Logo size={32} />
        <h1 style={{ marginTop: 18 }}>We couldn't load your account</h1>
        <p className="muted">You're signed in, but SEKT couldn't load your account just now. This is on our side. Please try again in a moment.</p>
        <p className="tiny faint">Details: {message}</p>
        <div className="row" style={{ marginTop: 18 }}>
          <button className="btn primary" disabled={busy} onClick={async () => { setBusy(true); await retry(); setBusy(false); }}>{busy ? <span className="spinner" /> : "Try again"}</button>
          <button className="btn ghost" onClick={() => logOut()}>Sign out</button>
        </div>
      </div>
    </div>
  );
}

function Aurora() {
  return null; // the old animated background; the flat theme has none
}

export function Footer() {
  return (
    <footer className="site-footer">
      <div className="row wrap" style={{ gap: 18 }}>
        <span className="faint">© {new Date().getFullYear()} {BRAND.name}</span>
        <div className="grow" />
        <Link to="/legal/terms">Terms</Link>
        <Link to="/legal/privacy">Privacy</Link>
        <Link to="/legal/acceptable-use">Acceptable use</Link>
        <Link to="/legal/cookies">Cookies</Link>
        <Link to="/legal/takedown">Copyright takedown</Link>
        <Link to="/report">Report abuse</Link>
        <Link to="/creators">Creator program</Link>
        <Link to="/status">Status</Link>
      </div>
    </footer>
  );
}

export function Public({ children }: { children: ReactNode }) {
  const { signedIn } = useApp();
  return (
    <div className="public">
      <header className="public-nav">
        <Link to="/" className="brand"><Logo size={28} /></Link>
        <div className="grow" />
        <Link className="btn sm ghost" to="/pricing">Pricing</Link>
        {signedIn ? <Link className="btn sm" to="/">Open dashboard</Link> : <>
          <Link className="btn sm ghost" to="/login">Sign in</Link>
          <Link className="btn sm primary" to="/signup">Start free</Link>
        </>}
      </header>
      <main className="public-main">{children}</main>
      <Footer />
    </div>
  );
}

function StorageNotice() {
  const [choice, setChoice] = useState(cookieChoice());
  useEffect(() => onCookieChoice(setChoice), []);
  if (choice) return null;
  return (
    <div className="glass strong storage-notice" role="region" aria-label="Cookie notice">
      <span className="small">We use essential storage to keep you signed in. With your OK, we also use Google Ads cookies to see which of our ads work. <Link to="/legal/cookies">Details</Link></span>
      <div className="row" style={{ gap: 8, flex: "none" }}>
        <button className="btn sm ghost" onClick={() => setCookieChoice("essential")}>Essential only</button>
        <button className="btn sm primary" onClick={() => setCookieChoice("ads")}>Accept</button>
      </div>
    </div>
  );
}

function Shell({ children }: { children: ReactNode }) {
  const { me, toast } = useApp();
  const nav = useNavigate();
  const loc = useLocation();
  const out = async () => {
    await logOut();
    toast("Signed out");
    nav("/");
  };
  const item = (path: string, icon: string, label: string) => (
    <Link className={`nav-item ${loc.pathname === path ? "active" : ""}`} to={path} aria-current={loc.pathname === path ? "page" : undefined}>
      <Icon name={icon} /> {label}
    </Link>
  );
  return (
    <div className="shell">
      <aside className="glass sidebar" aria-label="Main navigation">
        <div className="brand"><Logo size={30} /> <span className="chip violet tiny">BETA</span></div>
        {item("/", "home", "Dashboard")}
        {item("/exports", "film", "Exports")}
        {item("/settings", "cpu", "Settings")}
        {item("/pricing", "sparkles", "Plans")}
        {item("/support", "help", "Support")}
        {me?.is_admin && item("/admin", "layers", "Admin")}
        <div className="spacer" />
        <SidebarUpsell />
        <div className="nav-item" role="button" tabIndex={0} onClick={out} onKeyDown={(e) => e.key === "Enter" && out()} title={me?.email}>
          <Icon name="logout" /> <span className="ellipsis">Sign out · {me?.name}</span>
        </div>
      </aside>
      <main className="main scroll">
        <div className="app-header desktop-only"><div className="grow" /><WalletChip /></div>
        <nav className="glass mobile-nav" aria-label="Main navigation">
          <Link to="/" className="brand"><Logo size={24} /></Link>
          <div className="grow" />
          <WalletChip compact />
          {[["/", "home", "Dashboard"], ["/exports", "film", "Exports"], ["/pricing", "sparkles", "Plans"], ["/settings", "cpu", "Settings"], ["/support", "help", "Support"]].map(([path, icon, label]) => (
            <Link key={path} to={path} className={`btn sm icon ghost ${loc.pathname === path ? "active" : ""}`} aria-label={label} title={label}><Icon name={icon} size={17} /></Link>
          ))}
          <button className="btn sm icon ghost" onClick={out} aria-label="Sign out" title="Sign out"><Icon name="logout" size={17} /></button>
        </nav>
        {children}
        <Footer />
      </main>
    </div>
  );
}
