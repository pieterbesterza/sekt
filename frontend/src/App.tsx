import { createContext, useCallback, useContext, useEffect, useState, type ReactNode } from "react";
import { Navigate, Route, Routes, useLocation, useNavigate } from "react-router-dom";
import { api, setCsrf } from "./api";
import { Icon } from "./components/Icon";
import AuthPage from "./pages/Auth";
import Dashboard from "./pages/Dashboard";
import Editor from "./pages/Editor";

export type User = { id: string; email: string; name: string };

type Ctx = {
  user: User | null;
  setUser: (u: User | null) => void;
  toast: (text: string, kind?: "info" | "error" | "ok") => void;
};
const AppCtx = createContext<Ctx>(null as unknown as Ctx);
export const useApp = () => useContext(AppCtx);

type Toast = { id: number; text: string; kind: string };

export default function App() {
  const [user, setUser] = useState<User | null>(null);
  const [ready, setReady] = useState(false);
  const [toasts, setToasts] = useState<Toast[]>([]);

  useEffect(() => {
    api<{ user: User | null; csrf: string }>("/api/auth/me")
      .then((r) => {
        setCsrf(r.csrf);
        setUser(r.user);
      })
      .finally(() => setReady(true));
  }, []);

  const toast = useCallback((text: string, kind: "info" | "error" | "ok" = "info") => {
    const id = Date.now() + Math.random();
    setToasts((t) => [...t, { id, text, kind }]);
    setTimeout(() => setToasts((t) => t.filter((x) => x.id !== id)), kind === "error" ? 6000 : 3500);
  }, []);

  if (!ready) return <Aurora />;
  return (
    <AppCtx.Provider value={{ user, setUser, toast }}>
      <Aurora />
      <Routes>
        <Route path="/login" element={user ? <Navigate to="/" /> : <AuthPage mode="login" />} />
        <Route path="/signup" element={user ? <Navigate to="/" /> : <AuthPage mode="signup" />} />
        <Route path="/p/:id" element={<Protected><Editor /></Protected>} />
        <Route path="/exports" element={<Protected><Shell><Dashboard view="exports" /></Shell></Protected>} />
        <Route path="/" element={<Protected><Shell><Dashboard view="home" /></Shell></Protected>} />
        <Route path="*" element={<Navigate to="/" />} />
      </Routes>
      <div className="toast-wrap">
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

function Aurora() {
  return <div className="aurora"><i /><i /><i /></div>;
}

function Protected({ children }: { children: ReactNode }) {
  const { user } = useApp();
  const loc = useLocation();
  if (!user) return <Navigate to="/login" state={{ from: loc.pathname }} />;
  return <>{children}</>;
}

function Shell({ children }: { children: ReactNode }) {
  const { user, setUser, toast } = useApp();
  const nav = useNavigate();
  const loc = useLocation();
  const logout = async () => {
    try {
      await api("/api/auth/logout", { method: "POST" });
    } catch {
      /* ignore */
    }
    setUser(null);
    toast("Logged out");
    nav("/login");
  };
  const item = (path: string, icon: string, label: string) => (
    <div className={`nav-item ${loc.pathname === path ? "active" : ""}`} onClick={() => nav(path)}>
      <Icon name={icon} /> {label}
    </div>
  );
  return (
    <div className="shell">
      <aside className="glass sidebar">
        <div className="brand"><img src="/favicon.svg" alt="" /> Cutline <span className="chip violet tiny">BETA</span></div>
        {item("/", "home", "Dashboard")}
        {item("/exports", "film", "Exports")}
        <div className="spacer" />
        <div className="beta-card small">
          <div style={{ fontWeight: 650, marginBottom: 4 }}>Local beta</div>
          <div className="muted">Running on this machine. Your footage never leaves it.</div>
        </div>
        <div className="nav-item" onClick={logout} title={user?.email}>
          <Icon name="logout" /> <span className="ellipsis">Log out {user?.name ? `· ${user.name}` : ""}</span>
        </div>
      </aside>
      <main className="main scroll">{children}</main>
    </div>
  );
}
