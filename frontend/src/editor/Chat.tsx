import { isApp } from "../native";
import { useEffect, useLayoutEffect, useRef, useState } from "react";
import { Link } from "react-router-dom";
import { useApp } from "../App";
import { Icon } from "../components/Icon";
import { api } from "../api";
import { StyleGrid, TrendList } from "./Styles";
import Transcript from "./Transcript";
import { OutlineCard, RememberCard, type Beat } from "./Outline";
import type { Job, Msg, ProjectState } from "./types";

const MONTAGE_CHIPS = ["30-second vertical montage, best shots, on the beat", "Open on the most dramatic shot", "Add pop captions", "Warmer colours"];
const TALK_CHIPS = ["Remove the ums and pauses", "Keep the best 60 seconds", "Vertical with captions", "Add a title at the start"];
const NEXT_CHIPS = ["Make it punchier", "Pop captions", "Shorter, 30 seconds", "Teal & orange look", "Smooth crossfades"];
const HISTORY_KEY = "sekt-prompt-history";
const STEPS = ["Reading your request", "Looking through your footage", "Choosing the shots", "Building the edit", "Checking the result"];

function loadHistory(): string[] {
  try {
    return JSON.parse(localStorage.getItem(HISTORY_KEY) || "[]");
  } catch {
    return [];
  }
}

type Props = {
  messages: Msg[]; thinking: boolean; onSend: (m: string, opts?: { outline?: boolean }) => void; onStyle: (id: string) => void; onTrend: (id: string) => void; st: ProjectState; scope: string | null;
  setScope: (s: string | null) => void; onActivate: (n: number) => void; jobs: Job[];
  playhead: number; onSeek: (t: number) => void; onEdit: (ops: object[], label: string) => void;
  brand: { color: string | null; logo: string | null } | null; inputRef: React.RefObject<HTMLTextAreaElement>;
  onChooseStyle: () => void; initialDraft?: string;
  onBuild: (mid: string, beats: Beat[]) => void; onReload: () => void;
  smart?: SmartChip[]; // context chips from /suggestions, shown under the box
};

/** A chip from the server: a direct edit (free, through /edit) or a prompt (free when rules.py can do it). */
export type SmartChip = { id: string; label: string; kind: "edit" | "chat"; ai: boolean; prompt?: string; ops?: object[]; edit_label?: string };

/** The assistant: describe the video, get a version. The conversation stays readable (no bubbles for the AI, the
 *  list of changes folded away), and the box at the bottom always shows what a request costs. */
export default function Chat({ messages, thinking, onSend, onStyle, onTrend, st, scope, setScope, onActivate, jobs, playhead, onSeek, onEdit, brand, inputRef, onChooseStyle, initialDraft, onBuild, onReload, smart = [] }: Props) {
  const { me, models } = useApp();
  const [text, setText] = useState("");
  const [tab, setTab] = useState<"ai" | "text">("ai");
  const [showStyles, setShowStyles] = useState(false);
  const [skipOutline, setSkipOutline] = useState(false);
  const history = useRef<string[]>(loadHistory());
  const hpos = useRef(-1);
  const logRef = useRef<HTMLDivElement>(null);
  // the prompt the visitor typed on the landing page before signing up: seed the box once, don't clobber typing
  const seeded = useRef(false);
  useEffect(() => {
    if (seeded.current || !initialDraft) return;
    seeded.current = true;
    setText((t) => t || initialDraft);
    inputRef.current?.focus();
  }, [initialDraft, inputRef]);

  useEffect(() => {
    logRef.current?.scrollTo({ top: logRef.current.scrollHeight, behavior: "smooth" });
  }, [messages.length, thinking, tab]);
  useLayoutEffect(() => { // grow the box with the text, up to its max height
    const ta = inputRef.current;
    if (!ta) return;
    ta.style.height = "auto";
    ta.style.height = `${Math.min(ta.scrollHeight, 180)}px`;
  }, [text, inputRef]);

  const submit = (m?: string) => {
    const value = (m ?? text).trim();
    if (!value || thinking) return;
    onSend(value, firstAi && skipOutline ? { outline: false } : undefined);
    setText("");
    if (!m) { // typed prompts go into the ↑/↓ history (chips don't)
      history.current = [value, ...history.current.filter((h) => h !== value)].slice(0, 30);
      try { localStorage.setItem(HISTORY_KEY, JSON.stringify(history.current)); } catch { /* ignore */ }
    }
    hpos.current = -1;
    inputRef.current?.focus();
  };

  const media = st.assets.filter((a) => a.kind !== "audio");
  const ready = media.filter((a) => a.status === "ready");
  const analyzing = media.filter((a) => a.status === "analyzing" || a.status === "uploaded" || a.status === "uploading");
  const hasSpeech = ready.some((a) => a.flags.includes("speech"));
  const lastAi = [...messages].reverse().find((m) => m.role === "assistant");
  const aiSuggest: string[] = lastAi?.data?.suggestions ?? [];
  const chips = aiSuggest.length ? aiSuggest : st.current_version ? (smart.length ? [] : NEXT_CHIPS) : hasSpeech ? TALK_CHIPS : MONTAGE_CHIPS;
  const scoped = scope ? st.assets.find((a) => a.id === scope) : null;
  const clipName = (id: string) => st.assets.find((a) => a.id === id)?.filename ?? "a clip";
  // the first AI edit of a talking or promo video starts with a story outline (server decides); offer to skip it
  const firstAi = !(messages.length === 0 && st.versions.length > 0) && !messages.some((m) => m.data?.kind === "outline"
    || (m.data?.version > 0 && m.role === "assistant" && !["manual", "rules"].includes(m.data?.source)));
  const audioIds = new Set(st.assets.filter((a) => a.kind === "audio").map((a) => a.id));
  const analyzeJobs = jobs.filter((j) => j.kind === "analyze" && !audioIds.has(j.payload?.asset_id));
  const studyJob = jobs.find((j) => j.kind === "reference");
  const credits = me?.credits?.total;
  const chosen = (me as any)?.settings?.model as string | undefined;
  const price = models.find((m) => m.id === chosen)?.credits ?? 1;
  const sampleFree = !!st.project.sample && !!me?.sample_edit;
  const lowCredits = credits !== undefined && credits <= 2 && !sampleFree;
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
    quick.push({ label: "Captions in my brand colour", run: () => onEdit([{ op: "captions", enabled: true, highlight: brand.color }], "Captions in your brand colour") });

  return (
    <section className="chat ed-chat" aria-label="Assistant">
      <div className="panel-head">
        <div className="tabs" role="tablist">
          <button role="tab" aria-selected={tab === "ai"} className={`tab ${tab === "ai" ? "on" : ""}`} onClick={() => setTab("ai")}>Assistant</button>
          <button role="tab" aria-selected={tab === "text"} className={`tab ${tab === "text" ? "on" : ""}`} onClick={() => setTab("text")}>Transcript</button>
        </div>
        <span className="grow" />
        {tab === "ai" && st.current_version > 0 && (
          <button className={`btn xs ${showStyles ? "on" : "ghost"}`} onClick={() => setShowStyles((s) => !s)} aria-expanded={showStyles} title="Start over in another style">
            <Icon name="layers" size={13} /> Styles
          </button>
        )}
      </div>
      {tab === "text" ? <Transcript st={st} playhead={playhead} onSeek={onSeek} onEdit={onEdit} busy={thinking} /> : <>
        <div className="chat-log scroll" ref={logRef} aria-live="polite">
          {showStyles && st.current_version > 0 && (
            <div className="chat-styles">
              <div className="tiny faint" style={{ marginBottom: 8 }}>Trending looks, applied to this cut. Free, and you can undo.</div>
              <TrendList onPick={(id) => { setShowStyles(false); onTrend(id); }} disabled={thinking || ready.length === 0} />
              <div className="tiny faint" style={{ margin: "14px 0 8px" }}>Or start over in a style. Your current version stays in the history.</div>
              <StyleGrid value={st.project.style} onPick={(id) => { setShowStyles(false); onStyle(id); }} disabled={thinking || ready.length === 0} />
            </div>
          )}
          {messages.length === 0 && (
            <div className="msg assistant">
              <span className="mark"><Icon name="sparkles" size={13} /></span>
              <div className="welcome">
                <p>{st.assets.length === 0
                  ? "Add your raw clips on the right (or drop them anywhere). Once I've watched them, tell me what to make: the length, the vibe, the platform."
                  : analyzing.length
                    ? `I'm watching your footage (${analyzing.length} file${analyzing.length > 1 ? "s" : ""} to go). You can already tell me what you want.`
                    : `I've watched your ${ready.length} clip${ready.length === 1 ? "" : "s"}. Pick a style for a first cut in one click, or describe the video you want.`}</p>
                {!st.current_version && ready.length > 0 && <StyleGrid value={st.project.style} onPick={onStyle} disabled={thinking} />}
              </div>
            </div>
          )}
          {messages.map((m) => <Bubble key={m.id} m={m} onChooseStyle={st.reference_style ? onChooseStyle : undefined} onPick={submit} onActivate={onActivate} current={st.current_version}
            busy={thinking} clipName={clipName} onBuild={onBuild} onReload={onReload}
            onRetry={retryOf[m.id] && !thinking ? () => onSend(retryOf[m.id]) : undefined} />)}
          {thinking && <Thinking clips={ready.length} project={st.project.id} />}
          {analyzeJobs.length > 0 && (
            <div className="msg assistant">
              <span className="mark"><span className="spinner" style={{ width: 11, height: 11 }} /></span>
              <div>
                <div className="small">Watching {analyzeJobs.length} clip{analyzeJobs.length > 1 ? "s" : ""}…</div>
                {analyzeJobs.slice(0, 3).map((j) => (
                  <div key={j.id} style={{ marginTop: 6 }}>
                    <div className="tiny faint">{j.message}</div>
                    <div className={`progress ${j.status === "queued" ? "indeterminate" : ""}`}><i style={{ width: `${j.progress * 100}%` }} /></div>
                  </div>
                ))}
              </div>
            </div>
          )}
          {studyJob && (
            <div className="msg assistant">
              <span className="mark"><span className="spinner" style={{ width: 11, height: 11 }} /></span>
              <div>
                <div className="small">Copying that video's style…</div>
                <div style={{ marginTop: 6 }}>
                  <div className="tiny faint">{studyJob.message}</div>
                  <div className={`progress ${studyJob.status === "queued" ? "indeterminate" : ""}`}><i style={{ width: `${studyJob.progress * 100}%` }} /></div>
                </div>
              </div>
            </div>
          )}
        </div>
        <div className="chat-foot">
          {sampleFree && (
            <div className="credit-nudge small">
              <Icon name="wand" size={14} />
              <span className="grow">Your first AI edit on the sample footage is free. It doesn't use your credits.</span>
            </div>
          )}
          {lowCredits && (
            <div className="credit-nudge small">
              <Icon name="wand" size={14} />
              <span className="grow">{credits === 0 ? "You're out of AI credits. The timeline, music and quick edits still work for free." : `${credits} AI credit${credits === 1 ? "" : "s"} left. Hands-on edits are always free.`}</span>
              <Link to="/wallet" className="btn xs">Top up</Link>
            </div>
          )}
          {!thinking && ready.length > 0 && (quick.length > 0 || chips.length > 0) && (
            <div className="suggest" aria-label="Suggestions">
              {quick.map((q) => <button key={q.label} className="chip click accent" onClick={q.run}>{q.label}</button>)}
              {chips.slice(0, 5).map((c) => <button key={c} className="chip click" onClick={() => submit(c)}>{c}</button>)}
            </div>
          )}
          <div className="composer" data-tour="ask">
            {scoped && (
              <div style={{ padding: "8px 10px 0" }}>
                <span className="scope-pill"><span className="ellipsis">Only {scoped.filename}</span><button onClick={() => setScope(null)} aria-label="Edit the whole video"><Icon name="x" size={12} /></button></span>
              </div>
            )}
            <textarea ref={inputRef} id="chat-input" rows={1} value={text}
              placeholder={scoped ? `What should I do with ${scoped.filename}?` : st.current_version ? "Ask for a change… e.g. open on the drone shot" : "Describe your video… e.g. a 30-second TikTok of the best moments"}
              onChange={(e) => setText(e.target.value)} disabled={thinking} aria-label="Message the assistant"
              onKeyDown={(e) => {
                if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); submit(); }
                // ↑/↓ walk through earlier prompts while the box is empty or showing one of them
                else if ((e.key === "ArrowUp" || e.key === "ArrowDown") && (!text || hpos.current >= 0) && !e.shiftKey) {
                  e.preventDefault();
                  recall(e.key === "ArrowUp" ? 1 : -1);
                } else if (e.key === "Escape") (e.target as HTMLTextAreaElement).blur();
              }} />
            <div className="composer-bar">
              {firstAi && ready.length > 0 && (
                <label className="skip-outline tiny" title="On a first edit I plan the story with you before cutting. Tick to cut straight away.">
                  <input type="checkbox" checked={skipOutline} onChange={(e) => setSkipOutline(e.target.checked)} disabled={thinking} /> Skip outline
                </label>
              )}
              <span className="cost grow">{credits === undefined ? (isApp ? "" : "Enter to send · Shift+Enter for a new line") : `${price} credit${price > 1 ? "s" : ""} per AI edit · ${credits} left · simple edits are free`}</span>
              <button className="btn primary icon send" onClick={() => submit()} disabled={thinking || !text.trim()} title="Send (Enter)" aria-label="Send"><Icon name="send" size={15} /></button>
            </div>
          </div>
          {smart.length > 0 && st.current_version > 0 && (
            <div className="suggest smart-chips" aria-label="Quick next steps">
              {smart.map((c) => (
                <button key={c.id} className="chip click" disabled={thinking}
                  title={c.ai ? `Uses AI: ${price} credit${price > 1 ? "s" : ""}` : "Instant and free"}
                  onClick={() => c.kind === "edit" && c.ops ? onEdit(c.ops, c.edit_label || c.label) : c.prompt && onSend(c.prompt)}>
                  {c.label}{c.ai && <span className="chip-cost" aria-label={`${price} credit${price > 1 ? "s" : ""}`}><Icon name="wand" size={11} />{price}</span>}
                </button>
              ))}
            </div>
          )}
        </div>
      </>}
    </section>
  );
}

function Thinking({ clips, project }: { clips: number; project: string }) {
  const [i, setI] = useState(0);
  const [live, setLive] = useState<string | null>(null); // what the agent is really doing, once it has said
  useEffect(() => {
    const t = window.setInterval(() => setI((n) => Math.min(n + 1, 1)), 4000);
    const p = window.setInterval(() => {
      api<{ agent_status?: { text: string } | null }>(`/api/projects/${project}/status`)
        .then((r) => { if (r.agent_status?.text) setLive(r.agent_status.text); }).catch(() => {});
    }, 1500);
    return () => { window.clearInterval(t); window.clearInterval(p); };
  }, [project]);
  const step = live ?? (i === 1 && clips ? `Looking through ${clips} clip${clips === 1 ? "" : "s"}` : STEPS[i]);
  return (
    <div className="msg assistant">
      <span className="mark"><span className="spinner" style={{ width: 11, height: 11 }} /></span>
      <div className="thinking"><span key={i} className="step">{step}…</span></div>
    </div>
  );
}

function Bubble({ m, onChooseStyle, onPick, onActivate, current, onRetry, busy, clipName, onBuild, onReload }: {
  m: Msg; onChooseStyle?: () => void; onPick: (s: string) => void; onActivate: (n: number) => void; current: number; onRetry?: () => void;
  busy: boolean; clipName: (id: string) => string; onBuild: (mid: string, beats: Beat[]) => void; onReload: () => void;
}) {
  const d = m.data || {};
  if (m.role === "user") return <div className="msg user">{m.text}</div>;
  const isError = d.kind === "error";
  const hasVersion = d.version > 0;
  return (
    <div className={`msg assistant ${isError ? "error" : ""}`}>
      <span className="mark"><Icon name={isError ? "alert" : d.source === "manual" ? "scissors" : "sparkles"} size={13} /></span>
      <div className="body" style={{ minWidth: 0 }}>
        {m.text}
        {d.summary && d.summary.length > 0 && (
          <details className="changes" open={d.version === current && d.source !== "manual"}>
            <summary>
              {hasVersion && <span className="vtag">v{d.version}</span>}
              <span>{d.summary.length} change{d.summary.length === 1 ? "" : "s"}</span>
              <span className="chev"><Icon name="chevdown" size={13} /></span>
            </summary>
            <ul>{d.summary.map((s: string, i: number) => <li key={i}>{s}</li>)}</ul>
            {(d.version !== current && hasVersion) || (d.kind === "edit" && d.previous > 0 && d.version === current) ? (
              <div className="acts">
                {d.kind === "edit" && d.previous > 0 && d.version === current && (
                  <button className="btn xs" onClick={() => onActivate(d.previous)}><Icon name="undo" size={12} /> Undo</button>
                )}
                {d.version !== current && hasVersion && <button className="btn xs" onClick={() => onActivate(d.version)}>Go to v{d.version}</button>}
              </div>
            ) : null}
          </details>
        )}
        {d.kind === "question" && d.question?.options?.length > 0 && (
          <div className="chips" style={{ marginTop: 8 }}>
            {d.question.options.map((o: string) => <button key={o} className="chip click accent" onClick={() => onPick(o)}>{o}</button>)}
          </div>
        )}
        {d.kind === "outline" && Array.isArray(d.outline) && (
          <OutlineCard mid={m.id} beats={d.outline} built={!!d.built} busy={busy} clipName={clipName} onBuild={onBuild} />
        )}
        {d.remember && <RememberCard mid={m.id} offer={d.remember} onDone={onReload} />}
        {isError && onRetry && (
          <div className="row" style={{ marginTop: 8 }}><button className="btn xs" onClick={onRetry}><Icon name="redo" size={12} /> Try again</button></div>
        )}
        {d.kind === "reference" && onChooseStyle && (
          <div className="row" style={{ marginTop: 8 }}><button className="btn xs" onClick={onChooseStyle}>Choose what to copy</button></div>
        )}
        {d.kind === "needs_credits" && (
          <div className="row" style={{ marginTop: 8, gap: 6 }}>
            <Link className="btn xs primary" to="/wallet">Get credits</Link>
            <Link className="btn xs" to="/pricing">See plans</Link>
          </div>
        )}
        {(d.source || d.export_id) && (
          <div className="meta">
            {d.kind === "outline" ? <span className="tc">AI outline{d.credits_used ? ` · ${d.credits_used} credit${d.credits_used > 1 ? "s" : ""}, build included` : ""}</span>
              : d.included_with_outline ? <span className="tc">AI · {Math.round(d.planner_seconds || 0)}s · included with the outline</span>
              : d.source === "manual" ? <span>By hand · free</span> : d.source === "rules" ? <span>Instant · free</span>
              : d.planner_seconds ? <span className="tc">AI · {Math.round(d.planner_seconds)}s{d.credits_used ? ` · ${d.credits_used} credit${d.credits_used > 1 ? "s" : ""}` : ""}</span> : null}
            {d.export_id && <span>· export queued</span>}
          </div>
        )}
      </div>
    </div>
  );
}
