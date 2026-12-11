import { useEffect, useState } from "react";
import { Link, useSearchParams } from "react-router-dom";
import { api } from "../api";
import Logo from "../components/Logo";

/** The unsubscribe link in every lifecycle email. No sign-in: the link is signed. Opening it changes nothing until
 *  the button is pressed, so mail scanners that open links can't unsubscribe anyone. */
export default function Unsubscribe() {
  const [q] = useSearchParams();
  const u = q.get("u") ?? "", k = q.get("k") ?? "", s = q.get("s") ?? "";
  const [check, setCheck] = useState<{ ok: boolean; label: string } | null>(null);
  const [state, setState] = useState<"idle" | "busy" | "done" | "error">("idle");

  useEffect(() => {
    document.title = "Email settings · SEKT";
    if (!u || !k || !s) { setCheck({ ok: false, label: "" }); return; }
    api<{ ok: boolean; label: string }>(`/api/email/unsubscribe/check?${new URLSearchParams({ u, k, s })}`)
      .then(setCheck).catch(() => setCheck({ ok: false, label: "" }));
  }, [u, k, s]);

  const go = async () => {
    setState("busy");
    try {
      await api("/api/email/unsubscribe", { body: { u, k, s } });
      setState("done");
    } catch {
      setState("error");
    }
  };

  return (
    <main className="unsub">
      <div className="glass">
        <Link to="/" className="brand" style={{ padding: 0 }}><Logo size={30} /></Link>
        {!check ? <div style={{ marginTop: 22 }}><span className="spinner" /></div>
          : !check.ok ? (
            <>
              <h1>This link isn't valid</h1>
              <p className="muted">It may have been cut short by your email app. You can switch emails on or off in Settings.</p>
              <Link to="/settings#emails" className="btn" style={{ marginTop: 10 }}>Email settings</Link>
            </>
          ) : state === "done" ? (
            <>
              <h1>You're unsubscribed</h1>
              <p className="muted">SEKT won't send you “{check.label}” emails again. Sign-in codes still arrive. Changed your mind? Switch it back on in Settings.</p>
              <Link to="/settings#emails" className="btn" style={{ marginTop: 10 }}>Email settings</Link>
            </>
          ) : (
            <>
              <h1>Stop “{check.label}” emails?</h1>
              <p className="muted">You can switch each kind of email on or off in Settings any time.</p>
              {state === "error" && <p className="err small">That didn't work. Try again, or change it in Settings.</p>}
              <div className="row wrap" style={{ marginTop: 14, gap: 8 }}>
                <button className="btn primary" disabled={state === "busy"} onClick={go}>{state === "busy" ? <span className="spinner" /> : "Unsubscribe"}</button>
                <Link to="/settings#emails" className="btn ghost">Choose in Settings</Link>
              </div>
            </>
          )}
      </div>
    </main>
  );
}
