import { isApp, pickClips, type Uploadable } from "../native";
import { type FormEvent, useEffect, useMemo, useRef, useState } from "react";
import { Link } from "react-router-dom";
import { useApp } from "../App";
import { abs, api, fmtDur, fmtTime } from "../api";
import { Icon } from "../components/Icon";
import type { Uploading } from "../pages/Editor";
import type { Asset, Job, ProjectState } from "./types";

export type MediaTab = "footage" | "music" | "voice";
type Props = {
  st: ProjectState; jobs: Job[]; uploads: Uploading[]; scope: string | null; setScope: (s: string | null) => void;
  tab: MediaTab; setTab: (t: MediaTab) => void; busy: boolean;
  onFiles: (f: FileList | Uploadable[], intent: "footage" | "music" | "reference") => void; onDelete: (id: string) => void;
  onRetry: (key: string) => void; onDismiss: (key: string) => void; onEdit: (ops: object[], label: string) => void;
  onLink: (url: string) => Promise<void>; onChooseStyle: () => void; onAsk: (message: string) => void;
};

const FLAG_CLASS: Record<string, string> = { speech: "accent", blurry: "amber", shaky: "amber", dark: "amber", "no audio": "" };
const VIDEO_ACCEPT = "video/*,image/*,.mov,.mkv,.webm,.mts";
const AUDIO_ACCEPT = "audio/*,.mp3,.m4a,.wav,.aac,.ogg,.flac";

/** Footage and music live in separate tabs with their own upload buttons, so a song never lands among the clips
 *  and a clip never lands in the music list. Drops anywhere on the editor are sorted by file type. */
export default function Bin(p: Props) {
  const { st, tab, setTab } = p;
  const footage = st.assets.filter((a) => a.kind !== "audio");
  const tracks = st.assets.filter((a) => a.kind === "audio");
  const upF = p.uploads.filter((u) => u.intent !== "music");
  const upM = p.uploads.filter((u) => u.intent === "music");
  return (
    <aside className="bin ed-media" aria-label="Media">
      <div className="panel-head">
        <div className="tabs" role="tablist">
          <button role="tab" aria-selected={tab === "footage"} className={`tab ${tab === "footage" ? "on" : ""}`} onClick={() => setTab("footage")}>
            Footage{footage.length ? <span className="faint tc"> {footage.length}</span> : null}
          </button>
          <button role="tab" aria-selected={tab === "music"} className={`tab ${tab === "music" ? "on" : ""}`} onClick={() => setTab("music")}>
            Music{st.plan?.music?.track ? <span style={{ color: "var(--accent)" }}> ●</span> : null}
          </button>
          <button role="tab" aria-selected={tab === "voice"} className={`tab ${tab === "voice" ? "on" : ""}`} onClick={() => setTab("voice")}>
            Voice{st.plan?.voiceover?.length ? <span style={{ color: "var(--accent)" }}> ●</span> : null}
          </button>
        </div>
      </div>
      {tab === "footage" ? <Footage {...p} footage={footage} uploads={upF} />
        : tab === "music" ? <Music {...p} tracks={tracks} uploads={upM} /> : <Voice {...p} />}
    </aside>
  );
}

function Picker({ accept, intent, onFiles, label, hint, compact }: {
  accept: string; intent: "footage" | "music"; onFiles: Props["onFiles"]; label: string; hint: string; compact?: boolean;
}) {
  const ref = useRef<HTMLInputElement>(null);
  const [over, setOver] = useState(false);
  // in the app, footage comes through Android's photo picker and uploads natively (it survives leaving the app)
  const open = async () => {
    if (isApp && intent === "footage") {
      try {
        const clips = await pickClips();
        if (clips.length) onFiles(clips, intent);
        return;
      } catch { /* fall back to the browser's picker */ }
    }
    ref.current?.click();
  };
  return (
    <>
      <input ref={ref} type="file" multiple hidden accept={accept} onChange={(e) => { if (e.target.files?.length) onFiles(e.target.files, intent); e.target.value = ""; }} />
      {compact ? (
        <button className="btn sm" style={{ width: "100%" }} onClick={open}><Icon name="upload" size={14} /> {label}</button>
      ) : (
        <div className={`bin-drop ${over ? "over" : ""}`} role="button" tabIndex={0} onClick={open}
          onKeyDown={(e) => (e.key === "Enter" || e.key === " ") && open()}
          onDragEnter={() => setOver(true)} onDragLeave={() => setOver(false)}
          onDragOver={(e) => e.preventDefault()}
          onDrop={(e) => { e.preventDefault(); e.stopPropagation(); setOver(false); if (e.dataTransfer.files?.length) onFiles(e.dataTransfer.files, intent); }}>
          <Icon name="upload" size={20} />
          <b style={{ fontWeight: 600 }}>{label}</b>
          <span className="tiny faint">{hint}</span>
        </div>
      )}
    </>
  );
}

function UploadRows({ uploads, onRetry, onDismiss }: { uploads: Uploading[]; onRetry: Props["onRetry"]; onDismiss: Props["onDismiss"] }) {
  return (
    <>
      {uploads.map((u) => (
        <div key={u.key} className="up-row">
          <span className="ph">{u.error ? <Icon name="alert" size={15} /> : <span className="spinner" style={{ width: 13, height: 13 }} />}</span>
          <div className="grow">
            <div className="small ellipsis" style={{ fontWeight: 600 }}>{u.name}</div>
            {u.error ? <div className="tiny err-text">{u.error}</div> : (
              <>
                <div className="tiny faint tc">{u.stage === "shrinking" ? "Making a 1080p copy for a fast upload" : "Uploading"} {Math.round(u.progress * 100)}%</div>
                <div className="progress" style={{ marginTop: 4 }}><i style={{ width: `${u.progress * 100}%` }} /></div>
                {u.note && <div className="tiny faint" style={{ marginTop: 3 }}>{u.note}</div>}
              </>
            )}
          </div>
          {u.error && <>
            <button className="btn xs" onClick={() => onRetry(u.key)}>Retry</button>
            <button className="btn xs icon ghost" onClick={() => onDismiss(u.key)} aria-label="Dismiss"><Icon name="x" size={13} /></button>
          </>}
        </div>
      ))}
    </>
  );
}

function Footage(p: Props & { footage: Asset[] }) {
  const used = new Set(p.st.timeline.map((s) => s.asset_id));
  return (
    <div className="bin-body">
      {p.footage.length > 0 && <div className="tiny faint" style={{ margin: "0 2px 2px" }}>Click a clip to preview it and to point the chat at just that clip.</div>}
      <UploadRows uploads={p.uploads} onRetry={p.onRetry} onDismiss={p.onDismiss} />
      {p.footage.map((a) => (
        <Clip key={a.id} a={a} job={p.jobs.find((j) => j.kind === "analyze" && j.payload?.asset_id === a.id)} selected={p.scope === a.id}
          used={used.has(a.id)} onClick={() => p.setScope(p.scope === a.id ? null : a.id)} onDelete={() => p.onDelete(a.id)} />
      ))}
      <div data-tour="clips">
        <Picker accept={VIDEO_ACCEPT} intent="footage" onFiles={p.onFiles} compact={p.footage.length > 0}
          label={p.footage.length ? "Add footage" : "Add your clips"} hint="Video or photos, many at once" />
      </div>
      <Reference onFiles={p.onFiles} onLink={p.onLink} onChoose={p.onChooseStyle} has={!!p.st.reference} job={p.jobs.find((j) => j.kind === "reference")} />
    </div>
  );
}

/** A video to learn from, as a file or a link: SEKT measures how it's edited, then deletes it. It never joins the
 *  footage. Opens in place, not as a floating menu: this list scrolls, and would clip one. */
function Reference({ onFiles, onLink, onChoose, has, job }: { onFiles: Props["onFiles"]; onLink: Props["onLink"]; onChoose: () => void; has: boolean; job?: Job }) {
  const file = useRef<HTMLInputElement>(null);
  const toggle = useRef<HTMLButtonElement>(null);
  const panel = useRef<HTMLDivElement>(null);
  const [open, setOpen] = useState(false);
  const [paste, setPaste] = useState(false);
  const close = () => { setOpen(false); setPaste(false); };
  useEffect(() => { if (open) panel.current?.scrollIntoView({ block: "nearest" }); }, [open, paste]);
  if (job) return (
    <div className="ref-study" role="status">
      <div className="row" style={{ gap: 8 }}><span className="spinner" style={{ width: 13, height: 13 }} /><b className="small">Copying the style</b></div>
      <div className="tiny faint">{job.message}</div>
      <div className={`progress ${job.status === "queued" ? "indeterminate" : ""}`}><i style={{ width: `${job.progress * 100}%` }} /></div>
    </div>
  );
  return (
    <div className="ref" onKeyDown={(e) => { if (e.key === "Escape" && open) { close(); toggle.current?.focus(); } }}>
      <input ref={file} type="file" hidden accept="video/*" onChange={(e) => { if (e.target.files?.length) onFiles(e.target.files, "reference"); e.target.value = ""; close(); }} />
      <button ref={toggle} className="ref-btn" aria-expanded={open} aria-controls="ref-panel" onClick={() => (open ? close() : setOpen(true))}>
        <span className="ref-ico"><Icon name="eye" size={17} /></span>
        <span className="ref-txt">
          <b>{has ? "Copy a different video's style" : "Copy a video's style"}</b>
          <small>{has ? "Style saved. Choose what to copy." : "Edit your clips the way another video is edited"}</small>
        </span>
        <Icon name="chevronDown" size={16} className="ref-chev" />
      </button>
      {open && (
        <div ref={panel} id="ref-panel" className="ref-panel">
          {paste ? <LinkForm onLink={onLink} onBack={() => setPaste(false)} onDone={close} /> : <>
            {has && (
              <button className="ref-opt" onClick={() => { close(); onChoose(); }}>
                <Icon name="check" size={16} /><span><b>Choose what to copy</b><small>From the video you studied</small></span>
              </button>
            )}
            <button className="ref-opt" onClick={() => file.current?.click()}>
              <Icon name="upload" size={16} /><span><b>Upload a video</b><small>From this device</small></span>
            </button>
            <button className="ref-opt" onClick={() => setPaste(true)}>
              <Icon name="link" size={16} /><span><b>Paste a link</b><small>Instagram, Facebook, X</small></span>
            </button>
          </>}
        </div>
      )}
    </div>
  );
}

function LinkForm({ onLink, onBack, onDone }: { onLink: Props["onLink"]; onBack: () => void; onDone: () => void }) {
  const [url, setUrl] = useState("");
  const [allowed, setAllowed] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const submit = async (e: FormEvent) => {
    e.preventDefault();
    if (busy || !url.trim() || !allowed) return;
    setBusy(true);
    setError("");
    try {
      await onLink(url.trim());
      onDone();
    } catch (err: any) {
      setError(err.message || "That link didn't work. Please try again.");
      setBusy(false);
    }
  };
  return (
    <form className="ref-form" onSubmit={submit}>
      <label className="tiny muted" htmlFor="ref-url">Link to the video</label>
      <input id="ref-url" className="ref-input" type="text" inputMode="url" autoComplete="off" autoCapitalize="off" spellCheck={false} autoFocus
        placeholder="https://www.instagram.com/reel/…" value={url} aria-invalid={!!error} aria-describedby={error ? "ref-url-err" : undefined}
        onChange={(e) => { setUrl(e.target.value); setError(""); }} />
      {error && <div id="ref-url-err" className="err" role="alert">{error}</div>}
      <label className="check"><input type="checkbox" checked={allowed} onChange={(e) => setAllowed(e.target.checked)} /> <span className="small">I'm allowed to have SEKT study this video.</span></label>
      <div className="tiny faint">SEKT measures how it's edited, keeps those notes and deletes the video. Public videos only.</div>
      <div className="row" style={{ justifyContent: "space-between", gap: 8 }}>
        <button type="button" className="btn sm ghost" onClick={onBack} disabled={busy}>Back</button>
        <button type="submit" className="btn sm primary" disabled={busy || !url.trim() || !allowed}>
          {busy && <span className="spinner" style={{ width: 12, height: 12 }} />} Study this video
        </button>
      </div>
    </form>
  );
}

function Clip({ a, job, selected, used, onClick, onDelete }: { a: Asset; job?: Job; selected: boolean; used: boolean; onClick: () => void; onDelete: () => void }) {
  const [detail, setDetail] = useState<any>(null);
  const toggleTranscript = async (e: React.MouseEvent) => {
    e.stopPropagation();
    if (detail) return setDetail(null);
    setDetail(await api(`/api/assets/${a.id}`));
  };
  const ready = a.status === "ready";
  return (
    <div className={`clip ${selected ? "sel" : ""}`} onClick={ready ? onClick : undefined} role={ready ? "button" : undefined} tabIndex={ready ? 0 : -1}
      aria-pressed={ready ? selected : undefined} onKeyDown={(e) => ready && (e.key === "Enter" || e.key === " ") && (e.preventDefault(), onClick())}>
      <div className="ct">
        {a.thumb ? <img src={abs(a.thumb)} alt="" loading="lazy" /> : <div className="ph">{a.status === "failed" ? <Icon name="alert" /> : <span className="spinner" />}</div>}
        <div className="grow">
          <div className="row" style={{ gap: 4 }}>
            <div className="name ellipsis grow" title={a.filename}>{a.filename}</div>
            <span className="acts"><button className="btn xs icon ghost danger" title="Remove from the project" aria-label={`Remove ${a.filename}`} onClick={(e) => { e.stopPropagation(); onDelete(); }}><Icon name="trash" size={13} /></button></span>
          </div>
          {ready ? (
            <>
              <div className="sub tc">{fmtDur(a.duration)}{a.width ? ` · ${a.width}×${a.height}` : ""}{used ? " · in edit" : ""}</div>
              {a.flags.length > 0 && <div className="flags">{a.flags.map((f) => <span key={f} className={`chip ${FLAG_CLASS[f] ?? ""}`}>{f}</span>)}</div>}
            </>
          ) : a.status === "failed" ? (
            <div className="tiny err-text">{a.error || "Couldn't read this file"}</div>
          ) : (
            <>
              <div className="sub ellipsis">{job?.message || "Waiting to analyse"}</div>
              <div className={`progress ${!job || job.status === "queued" ? "indeterminate" : ""}`} style={{ marginTop: 5 }}><i style={{ width: `${(job?.progress ?? 0) * 100}%` }} /></div>
            </>
          )}
        </div>
      </div>
      {a.description && <div className="desc">{a.description}</div>}
      {ready && a.flags.includes("speech") && (
        <button className="btn xs ghost" style={{ marginTop: 4 }} onClick={toggleTranscript}>{detail ? "Hide transcript" : "Show transcript"}</button>
      )}
      {detail?.sentences && (
        <div className="transcript scroll" onClick={(e) => e.stopPropagation()}>
          {detail.sentences.map((s: any, i: number) => <p key={i}><b>{fmtTime(s.s)}</b>{s.text}</p>)}
        </div>
      )}
    </div>
  );
}

function Music(p: Props & { tracks: Asset[] }) {
  const { st, busy, onEdit } = p;
  const audioRef = useRef<HTMLAudioElement | null>(null);
  const [playing, setPlaying] = useState<string | null>(null);
  const m = st.plan?.music ?? {};
  const current: string | null = m.track ?? null;
  const [vol, setVol] = useState<number>(m.volume ?? 0.35);
  useEffect(() => setVol(m.volume ?? 0.35), [m.volume]);
  const segVol = st.timeline.length ? st.timeline.reduce((n, s) => n + (s.volume ?? 1), 0) / st.timeline.length : 1;
  const [orig, setOrig] = useState(segVol);
  useEffect(() => setOrig(segVol), [segVol]);
  useEffect(() => () => audioRef.current?.pause(), []);
  const canEdit = st.current_version > 0;
  const nameOf = (t: string) => t.startsWith("asset:") ? p.tracks.find((a) => `asset:${a.id}` === t)?.filename ?? "Your track"
    : st.music.find((x) => x.id === t)?.title ?? t;

  const listen = (id: string, url: string) => {
    audioRef.current?.pause();
    if (playing === id) { setPlaying(null); return; }
    const a = new Audio(abs(url));
    a.volume = 0.8;
    a.onended = () => setPlaying(null);
    a.play().catch(() => setPlaying(null));
    audioRef.current = a;
    setPlaying(id);
  };
  const use = (track: string, label: string) => onEdit([{ op: "music", track }], `Music: ${label}`);
  const [genre, setGenre] = useState<string>("all");
  const [energy, setEnergy] = useState<string>("any");
  const [q, setQ] = useState("");
  const [shown, setShown] = useState(30);
  const genres = useMemo(() => {
    const n = new Map<string, number>();
    for (const t of st.music) if (t.genre) n.set(t.genre, (n.get(t.genre) ?? 0) + 1);
    return [...n.entries()].sort((a, b) => b[1] - a[1]).map(([g]) => g);
  }, [st.music]);
  const lib = useMemo(() => {
    const words = q.trim().toLowerCase().split(/\s+/).filter(Boolean);
    return st.music.filter((t) => (genre === "all" || t.genre === genre) && (energy === "any" || t.energy === energy)
      && words.every((w) => `${t.title} ${t.genre ?? ""} ${t.moods.join(" ")}`.toLowerCase().includes(w)));
  }, [st.music, genre, energy, q]);
  useEffect(() => setShown(30), [genre, energy, q]);

  return (
    <div className="bin-body">
      {current ? (
        <div className="mix">
          <div className="row" style={{ gap: 8 }}>
            <Icon name="music" size={15} />
            <div className="grow"><div className="small ellipsis" style={{ fontWeight: 650 }}>{nameOf(current)}</div><div className="tiny faint">In your edit</div></div>
            <button className="btn xs ghost danger" disabled={busy} onClick={() => onEdit([{ op: "music", track: "none" }], "Removed the music")}>Remove</button>
          </div>
          <label className="mix-row"><span>Music</span>
            <input type="range" min={0} max={1} step={0.05} value={vol} disabled={busy} aria-label="Music volume"
              onChange={(e) => setVol(Number(e.target.value))}
              onPointerUp={() => vol !== m.volume && onEdit([{ op: "music", track: current, volume: vol }], `Music volume ${Math.round(vol * 100)}%`)}
              onKeyUp={() => vol !== m.volume && onEdit([{ op: "music", track: current, volume: vol }], `Music volume ${Math.round(vol * 100)}%`)} />
            <span className="v">{Math.round(vol * 100)}%</span>
          </label>
          <label className="mix-row"><span>Original sound</span>
            <input type="range" min={0} max={1.5} step={0.05} value={orig} disabled={busy || !st.timeline.length} aria-label="Volume of the clips' own sound"
              onChange={(e) => setOrig(Number(e.target.value))}
              onPointerUp={() => Math.abs(orig - segVol) > 0.01 && onEdit([{ op: "audio", volume: orig }], `Clip sound ${Math.round(orig * 100)}%`)}
              onKeyUp={() => Math.abs(orig - segVol) > 0.01 && onEdit([{ op: "audio", volume: orig }], `Clip sound ${Math.round(orig * 100)}%`)} />
            <span className="v">{Math.round(orig * 100)}%</span>
          </label>
          <label className="check small"><input type="checkbox" checked={!!m.duck} disabled={busy}
            onChange={(e) => onEdit([{ op: "music", track: current, duck: e.target.checked }], e.target.checked ? "Music ducks under speech" : "Music stays at one volume")} /> <span>Quieter when people talk</span></label>
          <label className="check small"><input type="checkbox" checked={!!m.beat_sync} disabled={busy}
            onChange={(e) => onEdit([{ op: "music", track: current, beat_sync: e.target.checked }], e.target.checked ? "Cuts on the beat" : "Cuts off the beat")} /> <span>Cut to the beat</span></label>
        </div>
      ) : (
        <div className="tiny faint" style={{ margin: "0 2px" }}>{canEdit ? "No music yet. Pick a track below or upload your own." : "Make a first edit, then pick its music here. Uploads you add now are kept for it."}</div>
      )}

      <div className="bin-section"><span className="grow">Your tracks</span></div>
      <UploadRows uploads={p.uploads} onRetry={p.onRetry} onDismiss={p.onDismiss} />
      {p.tracks.map((a) => {
        const id = `asset:${a.id}`;
        const ready = a.status === "ready";
        return (
          <div key={a.id} className={`track-row ${current === id ? "on" : ""}`}>
            <span className="ico">{ready || a.status === "failed" ? <Icon name={a.status === "failed" ? "alert" : "music"} size={15} /> : <span className="spinner" style={{ width: 13, height: 13 }} />}</span>
            <div className="grow">
              <div className="t ellipsis" title={a.filename}>{a.filename}</div>
              <div className="s tc">{ready ? fmtDur(a.duration) : a.status === "failed" ? "Couldn't read this file" : "Finding the beat…"}</div>
            </div>
            {current === id ? <span className="chip accent"><Icon name="check" size={12} /> In use</span>
              : <button className="btn xs" disabled={busy || !ready || !canEdit} onClick={() => use(id, a.filename)}>Use</button>}
            <button className="btn xs icon ghost danger" aria-label={`Delete ${a.filename}`} title="Delete this track" onClick={() => p.onDelete(a.id)}><Icon name="trash" size={13} /></button>
          </div>
        );
      })}
      <Picker accept={AUDIO_ACCEPT} intent="music" onFiles={p.onFiles} compact={p.tracks.length > 0}
        label="Upload a track" hint="MP3, M4A or WAV you own or have a licence for. It's used as soon as it's ready." />

      <div className="bin-section"><span className="grow">Library</span><span className="tiny faint" style={{ fontWeight: 400 }}>{st.music.length} tracks · free for any use</span></div>
      {!st.music.length && <div className="tiny faint">No library tracks yet.</div>}
      {st.music.length > 8 && (
        <div className="lib-filters">
          <input className="input sm" type="search" value={q} onChange={(e) => setQ(e.target.value)} placeholder="Search by name or mood" aria-label="Search the music library" />
          <div className="chips" role="group" aria-label="Genre">
            {["all", ...genres].map((g) => (
              <button key={g} className={`chip click ${genre === g ? "accent" : ""}`} aria-pressed={genre === g} onClick={() => setGenre(g)}>{g === "all" ? "All" : g}</button>
            ))}
          </div>
          <div className="seg-toggle sm" role="group" aria-label="Energy">
            {[["any", "Any energy"], ["calm", "Calm"], ["medium", "Medium"], ["energetic", "Energetic"]].map(([k, l]) => (
              <button key={k} className={energy === k ? "on" : ""} aria-pressed={energy === k} onClick={() => setEnergy(k)}>{l}</button>
            ))}
          </div>
        </div>
      )}
      {st.music.length > 0 && !lib.length && <div className="tiny faint" style={{ margin: "4px 2px" }}>Nothing matches. Try another genre or fewer words.</div>}
      {lib.slice(0, shown).map((t) => (
        <div key={t.id} className={`track-row ${current === t.id ? "on" : ""}`}>
          <button className="btn xs icon ghost" onClick={() => listen(t.id, t.url)} aria-label={playing === t.id ? "Stop" : `Listen to ${t.title}`} title={playing === t.id ? "Stop" : "Listen"}>
            <Icon name={playing === t.id ? "pause" : "play"} size={14} />
          </button>
          <div className="grow">
            <div className="t ellipsis">{t.title}</div>
            <div className="s">{t.genre ?? t.moods.slice(0, 2).join(", ")}{t.energy ? ` · ${t.energy}` : ""}{t.duration ? ` · ${fmtDur(t.duration)}` : ""}{t.bpm ? ` · ${Math.round(t.bpm)} BPM` : ""}</div>
          </div>
          {current === t.id ? <span className="chip accent"><Icon name="check" size={12} /> In use</span>
            : <button className="btn xs" disabled={busy || !canEdit} onClick={() => use(t.id, t.title)}>Use</button>}
        </div>
      ))}
      {lib.length > shown && <button className="btn sm ghost" onClick={() => setShown((n) => n + 40)}>Show more ({lib.length - shown} left)</button>}
    </div>
  );
}

type VoiceLine = { id: string; text: string; voice: string; start: number; duration: number; anchor: string };

/** AI voiceover (Creator and Pro): write the lines yourself, or let the AI write a script that fits the video. */
function Voice(p: Props) {
  const { st, busy, onEdit, onAsk } = p;
  const { me, reloadMe } = useApp();
  const paid = !!me?.plan && me.plan !== "free";
  const lines: VoiceLine[] = st.plan?.voiceover ?? [];
  const voices = me?.voice?.voices ?? [];
  const [voice, setVoice] = useState<string>(lines[lines.length - 1]?.voice ?? "aria");
  const [text, setText] = useState("");
  const [editingId, setEditingId] = useState<string | null>(null);
  const [draft, setDraft] = useState("");
  const canEdit = st.current_version > 0;
  const nameOf = (id: string) => voices.find((v) => v.id === id)?.name ?? id;

  // after a change the allowance moves
  const n = lines.length;
  useEffect(() => { if (paid) reloadMe(); }, [n]); // eslint-disable-line react-hooks/exhaustive-deps

  if (!paid) {
    return (
      <div className="bin-body">
        <div className="voice-lock">
          <span className="voice-lock-icon" aria-hidden="true"><Icon name="sparkles" size={18} /></span>
          <b>AI voiceover</b>
          <p className="small muted">A natural narrator reads a script over your video. SEKT can write the script for you, or you type it. The clips' own sound dips while it talks.</p>
          <p className="tiny faint">Included with Creator (about 20 minutes of narration a month) and Pro (about an hour).</p>
          <Link to="/pricing" className="btn sm primary">See plans</Link>
        </div>
      </div>
    );
  }

  const add = () => {
    const t = text.trim();
    if (!t) return;
    onEdit([{ op: "voiceover", text: t, voice }], "Added a voiceover line");
    setText("");
  };
  const save = (l: VoiceLine) => {
    const t = draft.trim();
    setEditingId(null);
    if (t && t !== l.text) onEdit([{ op: "voiceover", id: l.id, text: t }], "Rewrote a voiceover line");
  };
  const v = me?.voice;

  return (
    <div className="bin-body">
      <div className="mix">
        <div className="row" style={{ gap: 8 }}>
          <Icon name="sparkles" size={15} />
          <div className="grow"><div className="small" style={{ fontWeight: 650 }}>AI voiceover</div>
            <div className="tiny faint">{v ? `${v.minutes_left} min of narration left this month` : "Included with your plan"}</div></div>
        </div>
        <div className="chips" role="radiogroup" aria-label="Narrator">
          {voices.map((x) => (
            <button key={x.id} role="radio" aria-checked={voice === x.id} className={`chip click ${voice === x.id ? "accent" : ""}`} title={x.about}
              onClick={() => { setVoice(x.id); if (lines.length && lines.some((l) => l.voice !== x.id)) onEdit(lines.map((l) => ({ op: "voiceover", id: l.id, text: l.text, voice: x.id })), `Narrator: ${x.name}`); }}
              disabled={busy}>{x.name} <span className="faint">· {x.about}</span></button>
          ))}
        </div>
        <button className="btn sm" disabled={busy || !canEdit} onClick={() => onAsk(`Write a short voiceover script that fits this video and add it as an AI voiceover with the ${nameOf(voice)} voice.`)}>
          <Icon name="sparkles" size={14} /> Write a script for me
        </button>
        <span className="tiny faint">Uses 1 AI edit. Or type a line below.</span>
      </div>

      <div className="bin-section"><span className="grow">Lines</span>{lines.length > 0 && <button className="btn xs ghost danger" disabled={busy} onClick={() => onEdit([{ op: "remove_voiceover" }], "Removed the voiceover")}>Remove all</button>}</div>
      {!lines.length && <div className="tiny faint" style={{ margin: "0 2px" }}>{canEdit ? "No voiceover yet." : "Make a first edit, then add a voiceover here."}</div>}
      {lines.map((l) => (
        <div key={l.id} className="voice-row">
          <span className="tc tiny faint">{fmtTime(l.start)}</span>
          {editingId === l.id ? (
            <textarea className="input sm" rows={3} value={draft} maxLength={600} autoFocus aria-label="Voiceover line"
              onChange={(e) => setDraft(e.target.value)} onBlur={() => save(l)}
              onKeyDown={(e) => { if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); save(l); } if (e.key === "Escape") setEditingId(null); }} />
          ) : (
            <button className="voice-text" disabled={busy} onClick={() => { setEditingId(l.id); setDraft(l.text); }} title="Click to rewrite">{l.text}</button>
          )}
          <button className="btn xs icon ghost danger" aria-label="Remove this line" title="Remove" disabled={busy} onClick={() => onEdit([{ op: "remove_voiceover", id: l.id }], "Removed a voiceover line")}><Icon name="trash" size={13} /></button>
        </div>
      ))}
      <label className="fe-own" style={{ marginTop: 4 }}>
        <span className="tiny faint">New line (follows the last one)</span>
        <textarea className="input sm" rows={2} value={text} maxLength={600} disabled={!canEdit || busy} onChange={(e) => setText(e.target.value)}
          placeholder="e.g. Three days, two cities, one very tired camera."
          onKeyDown={(e) => { if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); add(); } }} />
      </label>
      <button className="btn sm primary" disabled={!text.trim() || !canEdit || busy} onClick={add}>Add line</button>
    </div>
  );
}
