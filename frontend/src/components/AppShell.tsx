// The Android app's frame: a top app bar with the screen's name, the page, and a bottom navigation bar (Material's
// pattern for 3–5 destinations on a phone). Plus the app-only flows that start outside a project: the "New video"
// button and Share to SEKT. The website keeps its own sidebar shell (App.tsx).
import React, { useCallback, useEffect, useRef, useState, type ReactNode } from "react";
import { Link, useLocation, useNavigate } from "react-router-dom";
import { api } from "../api";
import { useApp } from "../App";
import { handOff } from "../handoff";
import { onShared, pickClips, takeShared, tap, type Uploadable } from "../native";
import { WalletChip } from "../wallet/Wallet";
import { Icon } from "./Icon";
import Logo from "./Logo";

const TABS = [
  { path: "/", icon: "home", label: "Projects" },
  { path: "/exports", icon: "film", label: "Exports" },
  { path: "/wallet", icon: "sparkles", label: "Credits" },
  { path: "/settings", icon: "gear", label: "Settings" },
];
const TITLES: Record<string, string> = { "/exports": "Exports", "/wallet": "Credits", "/settings": "Settings", "/support": "Help", "/pricing": "Plans", "/referrals": "Refer and earn" };

export function AppShell({ children }: { children: ReactNode }) {
  const loc = useLocation();
  const title = TITLES[loc.pathname];
  const mainRef = useRef<HTMLElement>(null);
  const [scrolled, setScrolled] = useState(false);
  const lastY = useRef(0);
  useEffect(() => { mainRef.current?.scrollTo(0, 0); setScrolled(false); }, [loc.pathname]); // each tab opens at its top
  // the New video button folds to its + while scrolling down the list, and opens again on the way back up
  const onScroll = (e: React.UIEvent<HTMLElement>) => {
    const y = e.currentTarget.scrollTop;
    if (Math.abs(y - lastY.current) > 8) setScrolled(y > 48 && y > lastY.current);
    lastY.current = y;
  };
  return (
    <div className={`ashell ${scrolled ? "scrolled" : ""}`}>
      <header className="appbar">
        {title ? <h1 className="appbar-title">{title}</h1> : <Logo size={26} />}
        <div className="grow" />
        <WalletChip compact />
      </header>
      <main className="amain" ref={mainRef} onScroll={onScroll}><div key={loc.pathname} className="page-in">{children}</div></main>
      <nav className="navbar" aria-label="Main navigation">
        {TABS.map((t) => {
          const on = loc.pathname === t.path;
          return (
            <Link key={t.path} to={t.path} replace className={`navbar-item ${on ? "on" : ""}`} aria-current={on ? "page" : undefined}
              onClick={() => !on && tap()}>
              <span className="navbar-pill"><Icon name={t.icon} size={22} /></span>
              <span className="navbar-label">{t.label}</span>
            </Link>
          );
        })}
      </nav>
    </div>
  );
}

/** A Material bottom sheet. Closes on the scrim, Android's back button (via Escape) and the close button. */
export function BottomSheet({ title, onClose, children }: { title: string; onClose: () => void; children: ReactNode }) {
  useEffect(() => {
    const k = (e: KeyboardEvent) => e.key === "Escape" && onClose();
    window.addEventListener("keydown", k);
    return () => window.removeEventListener("keydown", k);
  }, [onClose]);
  return (
    <div className="overlay sheet-scrim" onClick={(e) => e.target === e.currentTarget && onClose()}>
      <div className="sheet" role="dialog" aria-modal="true" aria-label={title}>
        <div className="sheet-handle" aria-hidden="true" />
        <div className="sheet-head"><h2>{title}</h2><button className="btn icon ghost" onClick={onClose} aria-label="Close"><Icon name="x" /></button></div>
        {children}
      </div>
    </div>
  );
}

const projectName = () => `Video · ${new Date().toLocaleDateString([], { day: "numeric", month: "short" })}`;

/** Creates a project, hands it the clips and opens it; the editor asks for the rights check and uploads them. */
function useStartProject() {
  const { toast } = useApp();
  const nav = useNavigate();
  return useCallback(async (files: Uploadable[], into?: string) => {
    try {
      const pid = into ?? (await api<{ id: string }>("/api/projects", { body: { name: projectName(), style: null } })).id;
      handOff(pid, files);
      tap("success");
      nav(`/p/${pid}`);
    } catch (e: any) {
      toast(e.message, "error");
    }
  }, [nav, toast]);
}

/** Home's one primary action: record or pick footage and land in a new project with it uploading. */
export function NewVideoFab({ onEmpty }: { onEmpty: () => void }) {
  const [open, setOpen] = useState(false);
  const start = useStartProject();
  const camera = useRef<HTMLInputElement>(null);
  const gallery = useRef<HTMLInputElement>(null);
  const picked = (list: FileList | null) => {
    if (!list?.length) return;
    setOpen(false);
    start(Array.from(list));
  };
  return (
    <>
      <button className="fab" onClick={() => { tap(); setOpen(true); }}><Icon name="plus" size={22} /><span className="fab-label">New video</span></button>
      <input ref={camera} type="file" accept="video/*" capture="environment" hidden onChange={(e) => { picked(e.target.files); e.target.value = ""; }} />
      <input ref={gallery} type="file" accept="video/*,image/*" multiple hidden onChange={(e) => { picked(e.target.files); e.target.value = ""; }} />
      {open && (
        <BottomSheet title="New video" onClose={() => setOpen(false)}>
          <div className="sheet-list">
            <button className="sheet-item" onClick={async () => {
              try {
                const clips = await pickClips(); // native: keeps uploading when you leave the app
                if (clips.length) { setOpen(false); start(clips); }
              } catch {
                gallery.current?.click(); // the system picker isn't available: the browser's one
              }
            }}>
              <Icon name="image" size={22} /><span><b>Choose from gallery</b><small>Pick one or more clips and photos</small></span>
            </button>
            <button className="sheet-item" onClick={() => camera.current?.click()}>
              <Icon name="camera" size={22} /><span><b>Record a video</b><small>Film it now with your camera</small></span>
            </button>
            <button className="sheet-item" onClick={() => { setOpen(false); onEmpty(); }}>
              <Icon name="folder" size={22} /><span><b>Empty project</b><small>Name it and pick a style first</small></span>
            </button>
          </div>
          <p className="sheet-tip small faint">Tip: in your Gallery, select clips, tap Share and choose SEKT.</p>
        </BottomSheet>
      )}
    </>
  );
}

type Recent = { id: string; name: string; thumb: string | null; clips: number };

/** Share to SEKT: clips handed over by another app go into a new project or one the person picks. */
export function SharedClips() {
  const [clips, setClips] = useState<Uploadable[] | null>(null);
  const [recent, setRecent] = useState<Recent[]>([]);
  const start = useStartProject();
  useEffect(() => {
    const check = () => takeShared().then((c) => {
      if (!c.length) return;
      setClips(c);
      api<Recent[]>("/api/projects").then((p) => setRecent(p.slice(0, 4))).catch(() => setRecent([]));
    });
    check();
    return onShared(check);
  }, []);
  if (!clips) return null;
  const go = (into?: string) => { const c = clips; setClips(null); start(c, into); };
  const n = clips.length;
  return (
    <BottomSheet title={`Add ${n} ${n === 1 ? "clip" : "clips"} to…`} onClose={() => setClips(null)}>
      <div className="sheet-list">
        <button className="sheet-item" onClick={() => go()}>
          <Icon name="plus" size={22} /><span><b>A new project</b><small>{projectName()}</small></span>
        </button>
        {recent.map((p) => (
          <button key={p.id} className="sheet-item" onClick={() => go(p.id)}>
            <Icon name="film" size={22} /><span><b className="ellipsis">{p.name}</b><small>{p.clips} clip{p.clips === 1 ? "" : "s"}</small></span>
          </button>
        ))}
      </div>
    </BottomSheet>
  );
}
