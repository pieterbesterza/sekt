import { useState, type FormEvent } from "react";
import { Link } from "react-router-dom";
import { api } from "../api";
import { useApp } from "../App";
import { BRAND } from "../config";
import { DOCS } from "../legal/content";
import { useTitle } from "../title";

export function LegalPage({ doc }: { doc: keyof typeof DOCS }) {
  const d = DOCS[doc];
  useTitle(d.title);
  return (
    <article className="glass legal">
      <div className="tiny faint">Version {d.version}</div>
      <h1>{d.title}</h1>
      <p className="lead">{d.intro}</p>
      {d.sections.map((s) => (
        <section key={s.h} id={s.id}>
          <h2>{s.h}</h2>
          {s.p.map((p, i) => <p key={i}>{p}</p>)}
        </section>
      ))}
      <hr />
      <p className="small faint">Questions: <a href={`mailto:${BRAND.legal}`}>{BRAND.legal}</a>.</p>
    </article>
  );
}

const empty = {
  complainant_name: "", complainant_email: "", complainant_address: "", capacity: "Rights holder",
  work_description: "", infringing_material: "", remedial_action: "Remove or disable access to the material", signature: "",
};

export function TakedownPage() {
  useTitle("Copyright takedown");
  const { toast } = useApp();
  const [f, setF] = useState(empty);
  const [goodFaith, setGoodFaith] = useState(false);
  const [accurate, setAccurate] = useState(false);
  const [done, setDone] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const set = (k: keyof typeof empty) => (e: any) => setF({ ...f, [k]: e.target.value });
  const submit = async (e: FormEvent) => {
    e.preventDefault();
    setBusy(true);
    try {
      const r = await api<any>("/api/legal/takedown", { body: { ...f, good_faith: goodFaith, accurate_under_penalty: accurate } });
      if (r.ok) setDone(r.message);
      else toast(r.detail, "error");
    } catch (e: any) {
      toast(e.message, "error");
    } finally {
      setBusy(false);
    }
  };
  if (done) return <div className="glass legal"><h1>Notice received</h1><p>{done}</p><Link to="/">Back to SEKT</Link></div>;
  return (
    <form className="glass legal col" style={{ gap: 12 }} onSubmit={submit}>
      <h1>Copyright takedown notice</h1>
      <p className="lead">Use this form if you believe material on SEKT infringes your copyright. Notices are handled under section 77 of South Africa's Electronic Communications and Transactions Act and the US DMCA. You can also email <a href={`mailto:${BRAND.copyright}`}>{BRAND.copyright}</a>. Knowingly false notices can make you liable for damages.</p>
      <div className="grid2">
        <label className="field"><span>Your full name *</span><input className="input" required value={f.complainant_name} onChange={set("complainant_name")} /></label>
        <label className="field"><span>Email *</span><input className="input" type="email" required value={f.complainant_email} onChange={set("complainant_email")} /></label>
      </div>
      <label className="field"><span>Your physical address * (required by ECTA s77)</span><input className="input" required value={f.complainant_address} onChange={set("complainant_address")} /></label>
      <label className="field"><span>You are the…</span>
        <select className="input" value={f.capacity} onChange={set("capacity")}><option>Rights holder</option><option>Authorised agent of the rights holder</option></select>
      </label>
      <label className="field"><span>The work you own *</span><textarea className="input" rows={3} required value={f.work_description} onChange={set("work_description")} placeholder="e.g. my song “Example”, released 2024" /></label>
      <label className="field"><span>Where is the infringing material? *</span><textarea className="input" rows={3} required value={f.infringing_material} onChange={set("infringing_material")} placeholder="A SEKT link, export ID, or a description that lets us find it" /></label>
      <label className="field"><span>What should we do? *</span><input className="input" required value={f.remedial_action} onChange={set("remedial_action")} /></label>
      <label className="check"><input type="checkbox" checked={goodFaith} onChange={(e) => setGoodFaith(e.target.checked)} /> <span>I am acting in good faith and believe the use is not authorised by the rights holder, its agent or the law.</span></label>
      <label className="check"><input type="checkbox" checked={accurate} onChange={(e) => setAccurate(e.target.checked)} /> <span>The information in this notice is true and accurate, and I am the rights holder or authorised to act for them.</span></label>
      <label className="field"><span>Signature (type your full name) *</span><input className="input" required value={f.signature} onChange={set("signature")} /></label>
      <div><button className="btn primary" disabled={busy || !goodFaith || !accurate}>{busy ? <span className="spinner" /> : "Submit notice"}</button></div>
    </form>
  );
}

export function ReportPage() {
  useTitle("Report abuse");
  const { toast } = useApp();
  const [reason, setReason] = useState("other");
  const [details, setDetails] = useState("");
  const [where, setWhere] = useState("");
  const [email, setEmail] = useState("");
  const [ref, setRef] = useState<string | null>(null);
  const submit = async (e: FormEvent) => {
    e.preventDefault();
    try {
      const r = await api<any>("/api/legal/report", { body: { reason, details, where, contact_email: email || null } });
      setRef(r.reference);
    } catch (e: any) {
      toast(e.message, "error");
    }
  };
  if (ref) return <div className="glass legal"><h1>Thank you</h1><p>Your report was received (reference {ref}). Urgent reports are reviewed first.</p><Link to="/">Back to SEKT</Link></div>;
  return (
    <form className="glass legal col" style={{ gap: 12 }} onSubmit={submit}>
      <h1>Report abuse or illegal content</h1>
      <p className="lead">Tell us about content or behaviour on SEKT that breaks the law or our <Link to="/legal/acceptable-use">Acceptable Use Policy</Link>. For copyright, please use the <Link to="/legal/takedown">takedown form</Link>. If someone is in immediate danger, contact the police (10111 in South Africa).</p>
      <label className="field"><span>What's the problem?</span>
        <select className="input" value={reason} onChange={(e) => setReason(e.target.value)}>
          <option value="csam">Sexual content involving a minor</option>
          <option value="violence">Violence or threats</option>
          <option value="harassment">Harassment or hate</option>
          <option value="privacy">My image or privacy was used without consent</option>
          <option value="impersonation">Deepfake or impersonation</option>
          <option value="copyright">Copyright (please also use the takedown form)</option>
          <option value="other">Something else</option>
        </select>
      </label>
      <label className="field"><span>Details *</span><textarea className="input" rows={5} required minLength={5} value={details} onChange={(e) => setDetails(e.target.value)} /></label>
      <label className="field"><span>Where did you see it? (link or ID)</span><input className="input" value={where} onChange={(e) => setWhere(e.target.value)} /></label>
      <label className="field"><span>Your email (optional, if you'd like a reply)</span><input className="input" type="email" value={email} onChange={(e) => setEmail(e.target.value)} /></label>
      <div><button className="btn primary">Send report</button></div>
    </form>
  );
}
