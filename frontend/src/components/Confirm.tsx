import { useCallback, useRef, useState, type ReactNode } from "react";
import Modal from "./Modal";

type Ask = { title: string; body?: ReactNode; confirm?: string; danger?: boolean };

/** A styled replacement for window.confirm: `const [dialog, ask] = useConfirm(); if (await ask({...})) …`. */
export function useConfirm(): [ReactNode, (a: Ask) => Promise<boolean>] {
  const [ask, setAsk] = useState<Ask | null>(null);
  const resolver = useRef<(ok: boolean) => void>(() => {});
  const open = useCallback((a: Ask) => new Promise<boolean>((resolve) => {
    resolver.current = resolve;
    setAsk(a);
  }), []);
  const close = (ok: boolean) => {
    setAsk(null);
    resolver.current(ok);
  };
  const dialog = ask && (
    <Modal onClose={() => close(false)}>
      <h2>{ask.title}</h2>
      {ask.body && <div className="muted" style={{ marginTop: 8 }}>{ask.body}</div>}
      <div className="row" style={{ justifyContent: "flex-end", marginTop: 18 }}>
        <button className="btn ghost" onClick={() => close(false)}>Cancel</button>
        <button className={`btn ${ask.danger ? "danger" : "primary"}`} autoFocus onClick={() => close(true)}>{ask.confirm ?? "OK"}</button>
      </div>
    </Modal>
  );
  return [dialog, open];
}
