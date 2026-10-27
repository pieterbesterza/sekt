import { useEffect, useRef, useState } from "react";
import { Link } from "react-router-dom";
import { Icon } from "../components/Icon";
import { StyleChips, StyleGrid } from "./Styles";
import type { Job, Msg, ProjectState } from "./types";

const MONTAGE_CHIPS = [
  "Make a 45-second vertical video from these, best shots only, upbeat music cut to the beat",
  "Turn these into a 1-minute YouTube video with smooth crossfades",
  "Add captions, big and yellow",
  "Warmer colours",
];
const TALK_CHIPS = [
  "Remove the ums and pauses, make it vertical with captions",
  "Keep only the best 60 seconds",
  "Add a title card at the start",
  "Make the audio even and remove background hiss",
];
const NEXT_CHIPS = ["Shorter, 30 seconds", "Add captions", "Smooth crossfades", "Make it vertical", "Undo", "Export for YouTube"];

type Props = {
  messages: Msg[]; thinking: boolean; onSend: (m: string) => void; onStyle: (id: string) => void; st: ProjectState; scope: string | null;
  setScope: (s: string | null) => void; onActivate: (n: number) => void; jobs: Job[];
};

export default function Chat({ messages, thinking, onSend, onStyle, st, scope, setScope, onActivate, jobs }: Props) {
  const [text, setText] = useState("");
  const logRef = useRef<HTMLDivElement>(null);
  const taRef = useRef<HTMLTextAreaElement>(null);

  useEffect(() => {
    logRef.current?.scrollTo({ top: logRef.current.scrollHeight, behavior: "smooth" });
  }, [messages.length, thinking]);

  const submit = (m?: string) => {
    const value = (m ?? text).trim();
    if (!value) return;
    onSend(value);
    setText("");
    taRef.current?.focus();
  };

  const ready = st.assets.filter((a) => a.status === "ready");
  const analyzing = st.assets.filter((a) => a.status === "analyzing" || a.status === "uploaded");
  const hasSpeech = ready.some((a) => a.flags.includes("speech"));
  const chips = st.current_version ? NEXT_CHIPS : hasSpeech ? TALK_CHIPS : MONTAGE_CHIPS;
  const scoped = scope ? st.assets.find((a) => a.id === scope) : null;
  const analyzeJobs = jobs.filter((j) => j.kind === "analyze");

  return (
    <section className="glass chat">
      <div className="chat-head">
        <span style={{ color: "var(--violet-2)", display: "flex" }}><Icon name="sparkles" /></span>
        <div className="grow"><div style={{ fontWeight: 650 }}>Edit with AI</div><div className="tiny faint">Describe what you want. Every change is a new version.</div></div>
      </div>
      <div className="chat-log scroll" ref={logRef}>
        {messages.length === 0 && (
          <div className="msg assistant">
            {st.assets.length === 0
              ? "Hi! Drop your raw clips on the right (or anywhere on this page). Once I've watched them, tell me what you want: the length, the vibe, the platform."
              : analyzing.length
                ? `I'm watching your footage now (${analyzing.length} file${analyzing.length > 1 ? "s" : ""} left). You can type your request already.`
                : `I've watched your ${ready.length} clip${ready.length > 1 ? "s" : ""}. Pick a style to get a first cut in one click, or tell me what you want.`}
          </div>
        )}
        {!st.current_version && st.assets.length > 0 && (
          <div className="chat-styles">
            <div className="tiny faint" style={{ marginBottom: 8 }}>What are you making?</div>
            <StyleGrid value={st.project.style} onPick={onStyle} disabled={thinking || ready.length === 0} />
          </div>
        )}
        {messages.map((m) => <Bubble key={m.id} m={m} onPick={submit} onActivate={onActivate} current={st.current_version} />)}
        {thinking && <div className="msg assistant"><span className="typing"><i /><i /><i /></span></div>}
        {analyzeJobs.length > 0 && (
          <div className="glass" style={{ padding: "10px 12px", borderRadius: 12 }}>
            <div className="row small"><span className="spinner" /> <span className="grow">Analysing {analyzeJobs.length} clip{analyzeJobs.length > 1 ? "s" : ""}…</span></div>
            {analyzeJobs.slice(0, 3).map((j) => (
              <div key={j.id} style={{ marginTop: 6 }}>
                <div className="tiny faint">{j.message}</div>
                <div className={`progress ${j.status === "queued" ? "indeterminate" : ""}`}><i style={{ width: `${j.progress * 100}%` }} /></div>
              </div>
            ))}
          </div>
        )}
      </div>
      <div className="chat-foot">
        {ready.length > 0 && st.current_version > 0 && <StyleChips value={st.project.style} onPick={onStyle} disabled={thinking} />}
        {!thinking && ready.length > 0 && (
          <div className="chips">{chips.map((c) => <span key={c} className="chip click" onClick={() => submit(c)}>{c}</span>)}</div>
        )}
        {scoped && (
          <div className="row small">
            <span className="chip violet">Only: {scoped.filename}</span>
            <button className="btn sm ghost" onClick={() => setScope(null)}><Icon name="x" size={13} /> whole video</button>
          </div>
        )}
        <div className="prompt-box">
          <textarea ref={taRef} className="input" rows={2} value={text} placeholder={scoped ? `What should I do with ${scoped.filename}?` : "e.g. Make a 60-second TikTok, best moments, captions…"}
            onChange={(e) => setText(e.target.value)} disabled={thinking}
            onKeyDown={(e) => { if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); submit(); } }} />
          <button className="btn primary icon send" onClick={() => submit()} disabled={thinking || !text.trim()} title="Send (Enter)"><Icon name="send" size={16} /></button>
        </div>
      </div>
    </section>
  );
}

function Bubble({ m, onPick, onActivate, current }: { m: Msg; onPick: (s: string) => void; onActivate: (n: number) => void; current: number }) {
  const d = m.data || {};
  const isError = d.kind === "error";
  return (
    <div className={`msg ${m.role} ${isError ? "error" : ""}`}>
      {m.text}
      {d.summary && d.summary.length > 0 && (
        <div className="changes">
          <div className="title">
            <span>{d.kind === "edit" ? `What I changed · v${d.version}` : `v${d.version}`}</span>
            {d.kind === "edit" && d.previous > 0 && d.version === current && (
              <button className="btn sm ghost" style={{ height: 24 }} onClick={() => onPick("undo")}><Icon name="undo" size={13} /> Undo</button>
            )}
            {d.version !== current && d.version > 0 && (
              <button className="btn sm ghost" style={{ height: 24 }} onClick={() => onActivate(d.version)}>Use v{d.version}</button>
            )}
          </div>
          <ul>{d.summary.map((s: string, i: number) => <li key={i}>{s}</li>)}</ul>
        </div>
      )}
      {d.kind === "question" && d.question?.options?.length > 0 && (
        <div className="chips" style={{ marginTop: 9 }}>
          {d.question.options.map((o: string) => <span key={o} className="chip click violet" onClick={() => onPick(o)}>{o}</span>)}
        </div>
      )}
      {d.kind === "needs_credits" && (
        <div className="row" style={{ marginTop: 9, gap: 8 }}>
          <Link className="btn sm primary" to="/settings">Get credits</Link>
          <Link className="btn sm" to="/pricing">See plans</Link>
        </div>
      )}
      {d.kind === "needs_key" && (
        <div style={{ marginTop: 9 }}><Link className="btn sm primary" to="/pricing">See plans</Link></div>
      )}
      {m.role === "assistant" && (d.source || d.export_id) && (
        <div className="meta">
          {d.source === "rules" ? <span title="Handled instantly without the AI">⚡ instant</span> : d.planner_seconds ? <span>AI · {d.planner_seconds}s{d.credits_used ? ` · ${d.credits_used} credit${d.credits_used > 1 ? "s" : ""} · ${d.credits_left} left` : d.cost_usd ? ` · ~$${d.cost_usd.toFixed(3)}` : ""}</span> : null}
          {d.export_id && <span>· export queued</span>}
        </div>
      )}
    </div>
  );
}
