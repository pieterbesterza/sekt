import { Suspense, createContext, lazy, useCallback, useContext, useEffect, useState, type ReactNode } from "react";
import { Link, Navigate, Route, Routes, useLocation, useNavigate } from "react-router-dom";
import { api } from "./api";
import { Icon } from "./components/Icon";
import Logo from "./components/Logo";
import { LimitUpsell, SidebarUpsell } from "./components/Upsell";
import { MobileMenu, type MenuItem } from "./components/MobileMenu";
import { BRAND } from "./config";
import { auth, logOut, onAuth, redirectResult } from "./firebase";
import { cookieChoice, initConsent, onCookieChoice, setCookieChoice } from "./consent";

initConsent();
import AuthPage from "./pages/Auth";
import Dashboard from "./pages/Dashboard";
import Editor from "./pages/Editor";
import NotFound from "./pages/NotFound";
import Pricing from "./pages/Pricing";
import WalletPage, { WalletChip } from "./wallet/Wallet";
import Support from "./pages/Support";
import Settings from "./pages/Settings";
import { VerifyEmail, Welcome } from "./pages/Onboarding";
import { claimReferral } from "./referral";
import { UPDATE_EVENT, checkForUpdate, initApp, initCrashReports, initPush, installUpdate, isApp } from "./native";
import { AppShell, SharedClips } from "./components/AppShell";
import { AUTH_EVENT, resumeStart } from "./start";
import { REMIX_EVENT, resumeRemix } from "./remix";
import { todaysDoor, useHoliday } from "./holiday/advent";
import { Hat, Lights, Snow } from "./holiday/Decor";
import "./holiday/holiday.css";
const AuthModal = lazy(() => import("./components/AuthModal"));

// pages most people (and the whole Android app) never open load on demand, so starting up stays quick
const Admin = lazy(() => import("./pages/Admin"));
const Landing = lazy(() => import("./pages/Landing"));
const LegalPage = lazy(() => import("./pages/Legal").then((m) => ({ default: m.LegalPage })));
const ReportPage = lazy(() => import("./pages/Legal").then((m) => ({ default: m.ReportPage })));
const TakedownPage = lazy(() => import("./pages/Legal").then((m) => ({ default: m.TakedownPage })));
const Status = lazy(() => import("./pages/Status"));
const Watch = lazy(() => import("./pages/Watch"));
const Unsubscribe = lazy(() => import("./pages/Unsubscribe"));
const UseCase = lazy(() => import("./pages/UseCase"));
const Creators = lazy(() => import("./pages/Creators"));
const Referrals = lazy(() => import("./pages/Referrals"));
const ReferralHQ = lazy(() => import("./pages/ReferralHQ"));
const Advent = lazy(() => import("./holiday/Advent"));
const Tool = lazy(() => import("./pages/Tool"));

export type Me = {
  id: string; email: string; name: string; email_verified: boolean; is_admin: boolean; suspended: boolean;
  consent_ok: boolean; terms_version: string; privacy_version: string; require_verified: boolean;
  verify_mode: "code" | "link"; plan: string;
  settings: { model: string; tutorial?: "active" | "done" | "skipped" | null; emails?: { id: string; label: string; about: string; on: boolean }[] };
  sample_edit?: boolean; // the first AI edit on a sample project is free
  ai_available: boolean; can_checkout: boolean;
  voice?: { chars_per_month: number; used: number; left: number; minutes_left: number; voices: { id: string; name: string; about: string }[] };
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

  const navigate = useNavigate();
  const gateNow = !signedIn || !me ? "out" : (me.require_verified && !me.email_verified) ? "verify" : !me.consent_ok ? "consent" : "in";
  // "Try before you sign up": the landing page lets a visitor pick clips + a prompt, then fires AUTH_EVENT. Signed
  // out, we pop the sign-up modal; already in, we resume straight away. Either way resumeStart turns the stashed
  // clips into their first project once the account is fully set up.
  const [authOpen, setAuthOpen] = useState(false);
  useEffect(() => {
    const onReq = () => { if (gateNow === "in") resumeStart(navigate, toast); else setAuthOpen(true); };
    window.addEventListener(AUTH_EVENT, onReq);
    return () => window.removeEventListener(AUTH_EVENT, onReq);
  }, [gateNow, toast]); // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => { if (gateNow === "in") resumeStart(navigate, toast); }, [gateNow]); // eslint-disable-line react-hooks/exhaustive-deps
  // "Use this style" from a share page: copied into a new project once the account is ready (or right away)
  useEffect(() => { if (gateNow === "in") resumeRemix(navigate, toast); }, [gateNow]); // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => {
    const onRemix = () => { if (gateNow === "in") resumeRemix(navigate, toast); };
    window.addEventListener(REMIX_EVENT, onRemix);
    return () => window.removeEventListener(REMIX_EVENT, onRemix);
  }, [gateNow, toast]); // eslint-disable-line react-hooks/exhaustive-deps
  // an invite link this browser came in through: claimed once the account is fully set up
  useEffect(() => {
    if (gateNow !== "in") return;
    claimReferral().then((n) => { if (n) { toast(`Welcome! Your friend's invite added ${n} free AI edits.`, "ok"); reloadMe(); } });
  }, [gateNow, toast, reloadMe]);
  // Android: hardware back button (registered once; reads the current page at press time)
  useEffect(() => {
    initApp(() => navigate(-1), () => ["/", "/login"].includes(window.location.pathname), (path) => navigate(path));
  }, [navigate]);
  useEffect(() => { initCrashReports(me?.id); }, [me?.id]);
  useEffect(() => { if (gateNow === "in") initPush((pid) => navigate(`/p/${pid}`)); }, [gateNow, navigate]);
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
      <Suspense fallback={<div className="boot"><Logo size={40} /></div>}>
      <Routes>
        <Route path="/" element={gate === "in" ? <Shell><Dashboard view="home" /></Shell> : gate === "out" ? (isApp ? <Navigate to="/login" replace /> : <Landing />) : app(null)} />
        <Route path="/login" element={gate === "out" ? <AuthPage mode="login" /> : <Navigate to="/" replace />} />
        <Route path="/signup" element={gate === "out" ? <AuthPage mode="signup" /> : <Navigate to="/" replace />} />
        <Route path="/reset" element={<AuthPage mode="reset" />} />
        <Route path="/verify" element={gate === "verify" ? <VerifyEmail /> : <Navigate to="/" replace />} />
        <Route path="/welcome" element={gate === "consent" ? <Welcome /> : <Navigate to="/" replace />} />
        <Route path="/p/:id" element={app(<Editor />)} />
        <Route path="/exports" element={app(<Shell><Dashboard view="exports" /></Shell>)} />
        <Route path="/settings" element={app(<Shell><Settings /></Shell>)} />
        <Route path="/wallet" element={app(<Shell><WalletPage /></Shell>)} />
        <Route path="/referrals" element={app(<Shell><Referrals /></Shell>)} />
        <Route path="/referrals/dashboard" element={app(<Shell><ReferralHQ /></Shell>)} />
        <Route path="/support" element={app(<Shell><Support /></Shell>)} />
        <Route path="/advent" element={app(<Shell><Advent /></Shell>)} />
        <Route path="/admin" element={app(me?.is_admin ? <Shell><Admin /></Shell> : <NotFound />)} />
        <Route path="/pricing" element={gate === "in" ? <Shell><Pricing /></Shell> : <Public><Pricing /></Public>} />
        <Route path="/legal/terms" element={<Public><LegalPage doc="terms" /></Public>} />
        <Route path="/legal/privacy" element={<Public><LegalPage doc="privacy" /></Public>} />
        <Route path="/legal/acceptable-use" element={<Public><LegalPage doc="aup" /></Public>} />
        <Route path="/legal/cookies" element={<Public><LegalPage doc="cookies" /></Public>} />
        <Route path="/legal/refunds" element={<Public><LegalPage doc="refunds" /></Public>} />
        <Route path="/delete-account" element={<Public><LegalPage doc="deletion" /></Public>} />
        <Route path="/legal/takedown" element={<Public><TakedownPage /></Public>} />
        <Route path="/report" element={<Public><ReportPage /></Public>} />
        <Route path="/status" element={<Public><Status /></Public>} />
        <Route path="/w/:token" element={<Public><Watch /></Public>} />
        <Route path="/unsubscribe" element={<Public><Unsubscribe /></Public>} />
        <Route path="/for/:slug" element={<UseCase />} />
        <Route path="/tools/:slug" element={<Tool />} />
        <Route path="/creators" element={<Creators />} />
        <Route path="*" element={<Public><NotFound /></Public>} />
      </Routes>
      </Suspense>
      <OfflineBar />
      {isApp && <UpdateOffer />}
      <StorageNotice />
      {authOpen && gate === "out" && (
        <Suspense fallback={null}>
          <AuthModal note="Your clips are ready. Create a free account to make your video — it's free to start." onClose={() => setAuthOpen(false)} />
        </Suspense>
      )}
      {gate === "in" && <LimitUpsell />}
      {gate === "in" && isApp && <SharedClips />}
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
  const online = useOnline();
  useEffect(() => { if (online) retry(); }, [online, retry]); // back online: try again by itself
  if (!online) return (
    <div className="public center-page">
      <div className="glass strong gate">
        <Logo size={32} />
        <h1 style={{ marginTop: 18 }}>You're offline</h1>
        <p className="muted">SEKT needs the internet to load your projects. It carries on by itself as soon as you're connected again.</p>
      </div>
    </div>
  );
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
  if (isApp) return null; // the app's Settings tab has Help, Terms, Privacy and Sign out
  return (
    <footer className="site-footer">
      <div className="row wrap" style={{ gap: 18 }}>
        <span className="faint">© {new Date().getFullYear()} {BRAND.company}. {BRAND.name} is a brand of {BRAND.company}.</span>
        <div className="grow" />
        <Link to="/legal/terms">Terms</Link>
        <Link to="/legal/privacy">Privacy</Link>
        <Link to="/legal/refunds">Refunds</Link>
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
  const nav = useNavigate();
  if (isApp) return ( // legal pages and the like: a back arrow and the page, no website header or footer
    <div className="ashell">
      <header className="appbar">
        <button className="btn icon ghost" onClick={() => (window.history.length > 1 ? nav(-1) : nav("/"))} aria-label="Back"><Icon name="back" /></button>
        <Logo size={24} />
      </header>
      <main className="amain public-main">{children}</main>
    </div>
  );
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

/** Whether the browser thinks it has a connection, updated live. */
export function useOnline() {
  const [online, setOnline] = useState(() => navigator.onLine);
  useEffect(() => {
    const on = () => setOnline(true), off = () => setOnline(false);
    window.addEventListener("online", on);
    window.addEventListener("offline", off);
    return () => { window.removeEventListener("online", on); window.removeEventListener("offline", off); };
  }, []);
  return online;
}

/** A newer version is on Google Play: a quiet offer at the bottom, never a blocker (urgent ones install on start). */
function UpdateOffer() {
  const [show, setShow] = useState(false);
  useEffect(() => {
    const on = () => setShow(true);
    window.addEventListener(UPDATE_EVENT, on);
    checkForUpdate();
    return () => window.removeEventListener(UPDATE_EVENT, on);
  }, []);
  if (!show) return null;
  return (
    <div className="glass strong update-offer" role="status">
      <Icon name="sparkles" size={16} /><span className="grow small">A new version of SEKT is ready.</span>
      <button className="btn sm ghost" onClick={() => setShow(false)}>Later</button>
      <button className="btn sm primary" onClick={() => installUpdate()}>Update</button>
    </div>
  );
}

/** A slim bar while the connection is gone: uploads pause and resume, edits wait. */
function OfflineBar() {
  const online = useOnline();
  if (online) return null;
  return <div className="offline-bar" role="status"><Icon name="alert" size={15} /> You're offline. Uploads and edits carry on when you're back.</div>;
}

function StorageNotice() {
  const [choice, setChoice] = useState(cookieChoice());
  useEffect(() => onCookieChoice(setChoice), []);
  if (choice || isApp) return null; // the app has no ads tag, so only essential storage: nothing to ask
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
  if (isApp) return <AppShell>{children}</AppShell>;
  return <WebShell>{children}</WebShell>;
}

function WebShell({ children }: { children: ReactNode }) {
  const { me, toast } = useApp();
  const nav = useNavigate();
  const loc = useLocation();
  const out = async () => {
    await logOut();
    toast("Signed out");
    nav("/");
  };
  const { season, decorations, cal } = useHoliday();
  const waiting = !!todaysDoor(cal);
  const item = (path: string, icon: string, label: string, extra?: ReactNode) => (
    <Link className={`nav-item ${loc.pathname === path ? "active" : ""}`} to={path} aria-current={loc.pathname === path ? "page" : undefined}>
      <Icon name={icon} /> {label}{extra}
    </Link>
  );
  const mobile: MenuItem[] = [
    { to: "/", icon: "home", label: "Dashboard" },
    ...(season ? [{ to: "/advent", icon: "gift", label: "Advent", dot: waiting }] : []),
    { to: "/exports", icon: "film", label: "Exports" },
    { to: "/settings", icon: "cpu", label: "Settings" },
    { to: "/pricing", icon: "sparkles", label: "Plans" },
    { to: "/referrals", icon: "share", label: "Refer and earn" },
    { to: "/support", icon: "help", label: "Support" },
    ...(me?.is_admin ? [{ to: "/admin", icon: "layers", label: "Admin" }] : []),
  ];
  return (
    <div className={`shell ${decorations ? "holiday" : ""}`}>
      {decorations && <Snow />}
      <aside className="glass sidebar" aria-label="Main navigation">
        <div className="brand">{decorations && <Hat />}<Logo size={30} /></div>
        {item("/", "home", "Dashboard")}
        {season && item("/advent", "gift", "Advent", waiting ? <span className="nav-dot" title="Today's door is waiting" /> : null)}
        {item("/exports", "film", "Exports")}
        {item("/settings", "cpu", "Settings")}
        {item("/pricing", "sparkles", "Plans")}
        {item("/referrals", "share", "Refer and earn")}
        {item("/support", "help", "Support")}
        {me?.is_admin && item("/admin", "layers", "Admin")}
        <div className="spacer" />
        {!isApp && <SidebarUpsell />}
        <div className="nav-item" role="button" tabIndex={0} onClick={out} onKeyDown={(e) => e.key === "Enter" && out()} title={me?.email}>
          <Icon name="logout" /> <span className="ellipsis">Sign out · {me?.name}</span>
        </div>
      </aside>
      <main className="main scroll">
        {decorations && <Lights />}
        <div className="app-header desktop-only"><div className="grow" /><WalletChip /></div>
        <header className="mobile-nav">
          <Link to="/" className="brand"><Logo size={24} /></Link>
          <div className="grow" />
          <WalletChip compact />
          <MobileMenu items={mobile} label="Main navigation" footer={<>
            <SidebarUpsell />
            <button className="mmenu-item" onClick={out}>
              <Icon name="logout" size={20} /><span className="ellipsis">Sign out{me?.name ? ` · ${me.name}` : ""}</span>
            </button>
          </>} />
        </header>
        {children}
        <Footer />
      </main>
    </div>
  );
}
