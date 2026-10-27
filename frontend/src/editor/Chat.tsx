import { useEffect, useRef, useState } from "react";
import { Link } from "react-router-dom";
import { useApp } from "../App";
import { Icon } from "../components/Icon";
import { StyleChips, StyleGrid } from "./Styles";
import Transcript from "./Transcript";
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
const NEXT_CHIPS = ["Start with the best moment", "Pop captions", "Teal & orange look", "Shorter, 30 seconds",
  "Smooth crossfades", "Make it vertical", "Captions at the top", "Vintage look", "Export for YouTube"];
const HISTORY_KEY = "sekt-prompt-history";

function loadHistory(): string[] {
  try {
    return JSON.parse(localStorage.getItem(HISTORY_KEY) || "[]");
  } catch {
    return [];
  }
}

type Props = {
  messages: Msg[]; thinking: boolean; onSend: (m: string) => void; onStyle: (id: string) => void; st: ProjectState; scope: string | null;
  setScope: (s: string | null) => void; onActivate: (n: number) => void; jobs: Job[];
  playhead: number; onSeek: (t: number) => void; onEdit: (ops: object[], label: string) => void;
  brand: { color: string | null; logo: string | null } | null;
};

export default function Chat({ messages, thinking, onSend, onStyle, st, scope, setScope, onActivate, jobs, playhead, onSeek, onEdit, brand }: Props) {
  const { me } = useApp();
  const [text, setText] = useState("");
  const [tab, setTab] = useState<"ai" | "text">("ai");
  const history = useRef<string[]>(loadHistory());
  const hpos = useRef(-1);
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
    if (!m) { // typed prompts go into the ↑/↓ history (chips don't)
      history.current = [value, ...history.current.filter((h) => h !== value)].slice(0, 30);
      try { localStorage.setItem(HISTORY_KEY, JSON.stringify(history.current)); } catch { /* ignore */ }
    }
    hpos.current = -1;
    taRef.current?.focus();
  };

  const ready = st.assets.filter((a) => a.status === "ready");
  const analyzing = st.assets.filter((a) => a.status === "analyzing" || a.status === "uploaded");
  const hasSpeech = ready.some((a) => a.flags.includes("speech"));
  const chips = st.current_version ? NEXT_CHIPS : hasSpeech ? TALK_CHIPS : MONTAGE_CHIPS;
  const scoped = scope ? st.assets.find((a) => a.id === scope) : null;
  const analyzeJobs = jobs.filter((j) => j.kind === "analyze");
  const credits = me?.credits?.total;
  const lowCredits = credits !== undefined && credits <= 2;
  const recall = (dir: 1 | -1) => {
    const h = history.current;
    const next = Math.max(-1, Math.min(h.length - 1, hpos.current + dir));
    hpos.current = next;
    setText(next < 0 ? "" : h[next]);
  };
  // the user's prompt behind each error, so "Try again" can resend it
  const retryOf: Record<string, string> = {};
  let lastUser = "";
  for (const m of messages) {
    if (m.role === "user") lastUser = m.text;
    else if (m.data?.kind === "error" && lastUser) retryOf[m.id] = lastUser;
  }
  const quick: { label: string; run: () => void }[] = [];
  if (st.current_version && brand?.logo && !st.plan?.watermark?.enabled)
    quick.push({ label: "Add my logo", run: () => onEdit([{ op: "watermark", enabled: true }], "Added your logo") });
  if (st.current_version && brand?.color && st.plan?.captions?.highlight !== brand.color)
    quick.push({ label: "Use my brand colour", run: () => onEdit([{ op: "captions", enabled: true, highlight: brand.color }], "Captions in your brand colour") });

  return (
    <section className="glass chat">
      <div className="chat-head">
        <span style={{ color: "var(--violet-2)", display: "flex" }}><Icon name="sparkles" /></span>
        <div className="grow"><div style={{ fontWeight: 650 }}>{tab === "ai" ? "Edit with AI" : "Edit by text"}</div><div className="tiny faint">{tab === "ai" ? "Every change is a version" : "Cut words, fix captions"}</div></div>
        <div className="seg-toggle" role="tablist">
          <button role="tab" aria-selected={tab === "ai"} className={tab === "ai" ? "on" : ""} onClick={() => setTab("ai")}>Chat</button>
          <button role="tab" aria-selected={tab === "text"} className={tab === "text" ? "on" : ""} onClick={() => setTab("text")}>Transcript</button>
        </div>
      </div>
      {tab === "text" ? <Transcript st={st} playhead={playhead} onSeek={onSeek} onEdit={onEdit} busy={thinking} /> : <>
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
        {messages.map((m) => <Bubble key={m.id} m={m} onPick={submit} onActivate={onActivate} current={st.current_version}
          onRetry={retryOf[m.id] && !thinking ? () => onSend(retryOf[m.id]) : undefined} />)}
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
        {lowCredits && (
          <div className="credit-nudge small">
            <Icon name="wand" size={14} />
            <span className="grow">{credits === 0 ? "You're out of AI credits. Instant edits (⚡) and the timeline still work for free." : `${credits} AI credit${credits === 1 ? "" : "s"} left. Instant edits (⚡) are free.`}</span>
            <Link to="/wallet" className="btn sm">Top up</Link>
          </div>
        )}
        {!thinking && ready.length > 0 && (
          <div className="chips">
            {quick.map((q) => <span key={q.label} className="chip click violet" onClick={q.run}>{q.label}</span>)}
            {chips.map((c) => <span key={c} className="chip click" onClick={() => submit(c)}>{c}</span>)}
          </div>
        )}
        {scoped && (
          <div className="row small">
            <span className="chip violet">Only: {scoped.filename}</span>
            <button className="btn sm ghost" onClick={() => setScope(null)}><Icon name="x" size={13} /> whole video</button>
          </div>
        )}
        <div className="prompt-box">
          <textarea ref={taRef} id="chat-input" className="input" rows={2} value={text} placeholder={scoped ? `What should I do with ${scoped.filename}?` : "e.g. Make a 60-second TikTok, best moments, captions…"}
            onChange={(e) => setText(e.target.value)} disabled={thinking}
            onKeyDown={(e) => {
              if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); submit(); }
              // ↑/↓ walk through earlier prompts while the box is empty or showing one of them
              else if ((e.key === "ArrowUp" || e.key === "ArrowDown") && (!text || hpos.current >= 0) && !e.shiftKey) {
                e.preventDefault();
                recall(e.key === "ArrowUp" ? 1 : -1);
              } else if (e.key === "Escape") (e.target as HTMLTextAreaElement).blur();
            }} />
          <button className="btn primary icon send" onClick={() => submit()} disabled={thinking || !text.trim()} title="Send (Enter)"><Icon name="send" size={16} /></button>
        </div>
      </div>
      </>}
    </section>
  );
}

function Bubble({ m, onPick, onActivate, current, onRetry }: { m: Msg; onPick: (s: string) => void; onActivate: (n: number) => void; current: number; onRetry?: () => void }) {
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
      {isError && onRetry && (
        <div className="row" style={{ marginTop: 9 }}><button className="btn sm" onClick={onRetry}><Icon name="redo" size={13} /> Try again</button></div>
      )}
      {d.kind === "needs_credits" && (
        <div className="row" style={{ marginTop: 9, gap: 8 }}>
          <Link className="btn sm primary" to="/settings">Get credits</Link>
          <Link className="btn sm" to="/pricing">See plans</Link>
        </div>
      )}
      {m.role === "assistant" && (d.source || d.export_id) && (
        <div className="meta">
          {d.source === "manual" ? <span title="Edited by hand: free">✋ by hand</span> : d.source === "rules" ? <span title="Handled instantly without the AI">⚡ instant</span> : d.planner_seconds ? <span>AI · {d.planner_seconds}s{d.credits_used ? ` · ${d.credits_used} credit${d.credits_used > 1 ? "s" : ""} · ${d.credits_left} left` : d.cost_usd ? ` · ~$${d.cost_usd.toFixed(3)}` : ""}</span> : null}
          {d.export_id && <span>· export queued</span>}
        </div>
      )}
    </div>
  );
}
