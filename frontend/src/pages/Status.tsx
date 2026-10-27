import { useEffect, useState } from "react";
import { api } from "../api";
import { useTitle } from "../title";

type Check = { name: string; ok: boolean | null; detail: string };

export default function Status() {
  useTitle("Status");
  const [checks, setChecks] = useState<Check[]>([
    { name: "Website", ok: true, detail: "You're looking at it" },
    { name: "API", ok: null, detail: "Checking…" },
    { name: "Video engine", ok: null, detail: "Checking…" },
  ]);
  useEffect(() => {
    const t0 = performance.now();
    api<any>("/api/health")
      .then((h) => setChecks([
        { name: "Website", ok: true, detail: "You're looking at it" },
        { name: "API", ok: !!h.ok, detail: `Responded in ${Math.round(performance.now() - t0)} ms` },
        { name: "Video engine", ok: !!h.ffmpeg, detail: h.ffmpeg ? "Ready" : "Unavailable" },
      ]))
      .catch(() => setChecks((c) => c.map((x) => (x.name === "Website" ? x : { ...x, ok: false, detail: "Not responding" }))));
  }, []);
  const allOk = checks.every((c) => c.ok);
  return (
    <div className="glass legal">
      <h1>System status</h1>
      <p className="lead">{checks.some((c) => c.ok === null) ? "Checking…" : allOk ? "All systems working." : "Something isn't working. We've been alerted."}</p>
      <div className="col">
        {checks.map((c) => (
          <div key={c.name} className="row status-row">
            <span className={`dot ${c.ok === null ? "amber" : c.ok ? "green" : "red"}`} />
            <b>{c.name}</b><span className="grow" /><span className="muted small">{c.detail}</span>
          </div>
        ))}
      </div>
      <p className="small faint" style={{ marginTop: 18 }}>SEKT is in beta and runs on Google Cloud (us-central1). The first request after a quiet period can take a few seconds while servers wake up.</p>
    </div>
  );
}
