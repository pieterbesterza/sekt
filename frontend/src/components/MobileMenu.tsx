// The website's phone navigation: a burger in the header opens a panel from the right with every destination as a
// labelled row. Used by the signed-in shell (App.tsx) and the public pages' header (LandingNav). The Android app has
// its own bottom navigation (AppShell.tsx) and never shows this.
import { useEffect, useRef, useState, type ReactNode } from "react";
import { createPortal } from "react-dom";
import { Link, useLocation } from "react-router-dom";
import { Icon } from "./Icon";

export type MenuItem = { to: string; label: string; icon?: string; dot?: boolean; hash?: boolean };

export function MobileMenu({ items, footer, label = "Menu" }: { items: MenuItem[]; footer?: ReactNode; label?: string }) {
  const [open, setOpen] = useState(false);
  const loc = useLocation();
  const panel = useRef<HTMLDivElement>(null);
  const button = useRef<HTMLButtonElement>(null);
  const close = () => { setOpen(false); button.current?.focus({ preventScroll: true }); };

  useEffect(() => setOpen(false), [loc.pathname]);
  useEffect(() => {
    if (!open) return;
    const prev = document.documentElement.style.overflow;
    document.documentElement.style.overflow = "hidden";
    panel.current?.querySelector<HTMLElement>("a, button")?.focus({ preventScroll: true });
    const key = (e: KeyboardEvent) => {
      if (e.key === "Escape") { e.stopPropagation(); close(); }
      if (e.key !== "Tab" || !panel.current) return; // keep Tab inside the open panel
      const f = panel.current.querySelectorAll<HTMLElement>("a, button");
      const first = f[0], last = f[f.length - 1];
      if (e.shiftKey && document.activeElement === first) { e.preventDefault(); last.focus(); }
      else if (!e.shiftKey && document.activeElement === last) { e.preventDefault(); first.focus(); }
    };
    window.addEventListener("keydown", key);
    return () => { document.documentElement.style.overflow = prev; window.removeEventListener("keydown", key); };
  }, [open]);

  const anyDot = items.some((i) => i.dot);
  return (
    <>
      <button ref={button} className={`mmenu-btn ${anyDot ? "has-dot" : ""}`} aria-label={open ? "Close menu" : "Open menu"}
        aria-expanded={open} aria-controls="mmenu" onClick={() => setOpen((o) => !o)}>
        <Icon name="menu" size={22} />
      </button>
      {open && createPortal(
        <div className="mmenu-scrim" onClick={(e) => e.target === e.currentTarget && close()}>
          <div ref={panel} id="mmenu" className="mmenu" role="dialog" aria-modal="true" aria-label={label}>
            <div className="mmenu-head">
              <button className="mmenu-btn" aria-label="Close menu" onClick={close}><Icon name="x" size={22} /></button>
            </div>
            <nav className="mmenu-list" aria-label={label}>
              {items.filter((i) => !i.hash || document.querySelector(i.to)).map((i) => { // an in-page link only where that section exists
                const on = !i.hash && loc.pathname === i.to;
                const body = <>{i.icon && <Icon name={i.icon} size={20} />}<span>{i.label}</span>{i.dot && <span className="nav-dot" aria-label="new" />}</>;
                return i.hash
                  ? <a key={i.to} href={i.to} className="mmenu-item" onClick={() => setOpen(false)}>{body}</a>
                  : <Link key={i.to} to={i.to} className={`mmenu-item ${on ? "on" : ""}`} aria-current={on ? "page" : undefined}
                      onClick={() => setOpen(false)}>{body}</Link>;
              })}
            </nav>
            {footer && <div className="mmenu-foot" onClick={(e) => (e.target as HTMLElement).closest("a, button") && setOpen(false)}>{footer}</div>}
          </div>
        </div>,
        document.body,
      )}
    </>
  );
}
