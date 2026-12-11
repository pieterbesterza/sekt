import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { useNavigate, useParams } from "react-router-dom";
import { api, fmtBytes, fmtTime, uploadFile } from "../api";
import { keepOriginals, shrink, wantsFast } from "../fastUpload";
import { useApp } from "../App";
import { saveTutorial } from "../tutorial";
import Tutorial from "../editor/Tutorial";
import { useConfirm } from "../components/Confirm";
import { Icon } from "../components/Icon";
import Modal from "../components/Modal";
import { WalletChip } from "../wallet/Wallet";
import ActivityBar from "../editor/ActivityBar";
import Bin, { type MediaTab } from "../editor/Bin";
import Chat, { type SmartChip } from "../editor/Chat";
import { CompareModal, VersionTree } from "../editor/VersionTree";
import ExportModal from "../editor/ExportModal";
import Player, { type PlayerApi } from "../editor/Player";
import RightsModal from "../editor/RightsModal";
import FirstEdit from "../editor/FirstEdit";
import StylePicker from "../editor/StylePicker";
import Timeline from "../editor/Timeline";
import type { Job, Msg, ProjectState } from "../editor/types";
import { HANDOFF_EVENT, takeHandoff } from "../handoff";
import { takeDraft } from "../start";
import { RESUME_EVENT, askNotifications, isApp, tap, type Uploadable } from "../native";

export type Uploading = { key: string; name: string; progress: number; intent: "footage" | "music" | "reference"; error?: string;
  stage?: "shrinking" | "uploading"; note?: string };
type Pending = { file: Uploadable; intent: "footage" | "music" | "reference"; fast?: boolean };
type MobileTab = "chat" | "tl" | "media";

const LAYOUT = "sekt-editor-layout";
const isAudio = (f: Uploadable) => f.type.startsWith("audio/") || /\.(mp3|m4a|wav|aac|ogg|flac|opus)$/i.test(f.name);

function loadLayout(): { chatW: number; mediaOpen: boolean } {
  try {
    return { chatW: 360, mediaOpen: true, ...JSON.parse(localStorage.getItem(LAYOUT) || "{}") };
  } catch {
    return { chatW: 360, mediaOpen: true };
  }
}

export default function Editor() {
  const { id = "" } = useParams();
  const { toast, me, reloadMe } = useApp();
  const nav = useNavigate();
  const [st, setSt] = useState<ProjectState | null>(null);
  const [jobs, setJobs] = useState<Job[]>([]);
  const [pending, setPending] = useState<Msg[]>([]);
  const [thinking, setThinking] = useState(false);
  const [scope, setScope] = useState<string | null>(null);
  const [uploads, setUploads] = useState<Uploading[]>([]);
  const [showExport, setShowExport] = useState(false);
  const [mediaTab, setMediaTab] = useState<MediaTab>("footage");
  const [mTab, setMTab] = useState<MobileTab>("chat");
  const [layout, setLayout] = useState(loadLayout);
  const [name, setName] = useState("");
  const [playhead, setPlayhead] = useState(0);
  const player = useRef<PlayerApi | null>(null);
  const chatInput = useRef<HTMLTextAreaElement>(null);
  const [selected, setSelected] = useState<string | null>(null);
  const [editing, setEditing] = useState(false);
  const [dragging, setDragging] = useState(false);
  const dragDepth = useRef(0);
  const [showKeys, setShowKeys] = useState(false);
  const [showVersions, setShowVersions] = useState(false);
  const [comparing, setComparing] = useState<[number, number] | null>(null);
  const [chips, setChips] = useState<SmartChip[]>([]);
  const [brand, setBrand] = useState<{ color: string | null; logo: string | null } | null>(null);
  const [dialog, confirm] = useConfirm();
  const files = useRef<Map<string, Pending>>(new Map()); // kept so a failed upload can be retried
  // music uploaded by the user: used as soon as it's ready (kept across reloads, per project)
  const autoKey = `sekt-auto-music-${id}`;
  const autoUse = useRef<Set<string>>(new Set((() => { try { return JSON.parse(sessionStorage.getItem(autoKey) || "[]"); } catch { return []; } })()));
  const saveAuto = () => { try { sessionStorage.setItem(autoKey, JSON.stringify([...autoUse.current])); } catch { /* ignore */ } };

  useEffect(() => {
    api("/api/brand").then(setBrand).catch(() => {});
  }, []);
  useEffect(() => {
    try { localStorage.setItem(LAYOUT, JSON.stringify(layout)); } catch { /* private mode */ }
  }, [layout]);

  const load = useCallback(async () => {
    try {
      const s = await api<ProjectState>(`/api/projects/${id}`);
      setSt(s);
      setName((n) => n || s.project.name);
    } catch (e: any) {
      if (e.status === 404) {
        toast("Project not found", "error");
        nav("/");
      }
    }
  }, [id, nav, toast]);

  useEffect(() => {
    load();
    window.addEventListener(RESUME_EVENT, load); // back in the app: pick up what finished meanwhile
    window.addEventListener("online", load);
    return () => { window.removeEventListener(RESUME_EVENT, load); window.removeEventListener("online", load); };
  }, [load]);

  // live job progress: poll quickly while something is running, slowly when idle; reload when a job finishes
  useEffect(() => {
    let stop = false;
    let lastKey = "";
    let timer: number;
    const tick = async () => {
      let busy = false;
      try {
        const snap = await api<any>(`/api/projects/${id}/status`);
        setJobs(snap.jobs || []);
        busy = (snap.jobs || []).length > 0;
        const key = JSON.stringify([snap.last_job_at, snap.current_version]);
        if (lastKey && key !== lastKey) load();
        lastKey = key;
      } catch {
        /* transient; try again */
      }
      if (!stop) timer = window.setTimeout(tick, document.hidden ? 15000 : busy ? 1500 : 6000);
    };
    tick();
    return () => {
      stop = true;
      window.clearTimeout(timer);
    };
  }, [id, load]);

  const send = async (message: string, opts?: { outline?: boolean }) => {
    tap();
    if (!message.trim() || thinking) return;
    const temp: Msg = { id: "tmp" + Date.now(), role: "user", text: message, data: { scope_asset_id: scope }, created_at: new Date().toISOString() };
    setPending([temp]);
    setThinking(true);
    try {
      // where the user is looking, so "here" and "this clip" mean something to the AI
      await api(`/api/projects/${id}/chat`, { body: { message, scope_asset_id: scope, playhead: scope ? null : Math.max(0, playhead), selected, ...opts } });
      await load();
      if (me?.credits) reloadMe(); // the balance may have changed
    } catch (e: any) {
      toast(e.message, "error");
    } finally {
      setPending([]);
      setThinking(false);
    }
  };

  /** "Build it" on a story outline: cuts the video to the (possibly edited) beats. Included in the outline's credit. */
  const build = async (mid: string, beats: object[]) => {
    if (thinking) return;
    tap();
    setThinking(true);
    try {
      await api(`/api/projects/${id}/outline/${mid}/build`, { body: { beats } });
      await load();
      if (me?.credits) reloadMe();
    } catch (e: any) {
      toast(e.message, "error");
      load();
    } finally {
      setThinking(false);
    }
  };

  /** Hands-on edits from the timeline, transcript, viewer and music panel: no AI, no credits, one version each. */
  const edit = useCallback(async (ops: object[], label: string) => {
    if (editing || thinking) return;
    setEditing(true);
    try {
      await api(`/api/projects/${id}/edit`, { body: { ops, label } });
      await load();
    } catch (e: any) {
      toast(e.message, "error");
    } finally {
      setEditing(false);
    }
  }, [editing, thinking, id, load, toast]);

  const applyStyle = async (style: string) => {
    if (thinking) return;
    setThinking(true);
    try {
      await api(`/api/projects/${id}/style`, { body: { style } });
      await load();
    } catch (e: any) {
      toast(e.message, "error");
    } finally {
      setThinking(false);
    }
  };

  const applyTrend = async (trend: string) => {
    if (thinking) return;
    setThinking(true);
    try {
      await api(`/api/projects/${id}/trend`, { body: { trend } });
      await load();
    } catch (e: any) {
      toast(e.message, "error");
    } finally {
      setThinking(false);
    }
  };

  const closeTutorial = async (finished: boolean) => {
    try {
      await saveTutorial(finished ? "done" : "skipped");
      await reloadMe();
      if (!finished) toast("Guide closed. Reopen it any time with the ? button.");
    } catch (e: any) {
      toast(e.message, "error");
    }
  };
  const openTutorial = async () => {
    try {
      await saveTutorial("active");
      await reloadMe();
    } catch (e: any) {
      toast(e.message, "error");
    }
  };

  // When the first footage is ready, ask what to make (nothing is edited until they say so). Asked once per project.
  const [asking, setAsking] = useState(false);
  const askedKey = `sekt-first-edit-${id}`;
  const asked = useRef(false);
  useEffect(() => {
    // an outline is a reply without a version yet, so a started chat also counts as "already asked"
    if (!st || asked.current || st.current_version || st.messages?.length || thinking || me?.settings?.tutorial === "active") return;
    const media = st.assets.filter((a) => a.kind !== "audio");
    if (!media.length || media.some((a) => a.status !== "ready" && a.status !== "failed")) return;
    if (!media.some((a) => a.status === "ready")) return;
    asked.current = true;
    try { if (localStorage.getItem(askedKey)) return; } catch { /* private window: ask */ }
    setAsking(true);
  }); // eslint-disable-line react-hooks/exhaustive-deps
  const doneAsking = () => {
    setAsking(false);
    try { localStorage.setItem(askedKey, "1"); } catch { /* ignore */ }
  };

  // a track uploaded from the Music tab goes into the edit as soon as it's analysed (and there's an edit)
  useEffect(() => {
    if (!st || !st.current_version || editing || thinking) return;
    const readyTrack = st.assets.find((a) => autoUse.current.has(a.id) && a.status === "ready");
    if (readyTrack) {
      autoUse.current.delete(readyTrack.id);
      saveAuto();
      edit([{ op: "music", track: `asset:${readyTrack.id}` }], `Music: ${readyTrack.filename}`);
      toast(`“${readyTrack.filename}” is now the music`, "ok");
    }
    for (const a of st.assets) if (autoUse.current.has(a.id) && a.status === "failed") autoUse.current.delete(a.id);
  }, [st, editing, thinking, edit, toast]);

  // the verdict on a style reference arrives in the chat, which is another tab on phones
  const studying = jobs.some((j) => j.kind === "reference");
  const wasStudying = useRef(false);
  useEffect(() => {
    if (wasStudying.current && !studying) setMTab("chat");
    wasStudying.current = studying;
  }, [studying]);
  // a finished study asks once what to copy, whether it ended just now or while they were away
  const [choosing, setChoosing] = useState(false);
  const styleView = st?.reference_style;
  const styleKey = styleView && !styleView.picked ? `sekt-ref-seen-${id}-${styleView.studied_at ?? "old"}` : "";
  useEffect(() => {
    if (!styleKey) return;
    try {
      if (localStorage.getItem(styleKey)) return;
      localStorage.setItem(styleKey, "1");
    } catch { /* private window: it asks once per visit */ }
    setChoosing(true);
  }, [styleKey]);
  const saveStyle = async (picked: string[], run: boolean) => {
    await api(`/api/projects/${id}/reference/picks`, { body: { picked } });
    await load();
    setChoosing(false);
    setMTab("chat");
    // fixed words: nothing the AI read off someone else's video goes into a message from the user
    if (run) send("Match the reference video, using only the parts I picked.");
    else toast("Saved. Add a clip, then say “match the reference”.", "ok");
  };
  const studyLink = async (url: string) => {
    const r = await api<{ job: Job }>(`/api/projects/${id}/reference-link`, { body: { url, rights_confirmed: true } });
    setJobs((j) => [...j, r.job]);
  };

  const [pendingFiles, setPendingFiles] = useState<Pending[] | null>(null);
  const [draft0, setDraft0] = useState(""); // a prompt carried over from the landing page's "try before you sign up"
  /** Every way in (drop anywhere, the viewer, either media tab) ends here. Without an explicit intent, files are
   *  sorted by type: songs go to Music, everything else to Footage. */
  const addFiles = (list: FileList | Uploadable[], intent?: "footage" | "music" | "reference") => {
    const arr = Array.from(list);
    if (!arr.length) return;
    const items = arr.map((file) => ({ file, intent: intent ?? (isAudio(file) ? "music" : "footage") } as Pending));
    const wrong = items.filter((p) => (p.intent === "music") !== isAudio(p.file));
    if (wrong.length) {
      toast(intent === "music" ? `${wrong[0].file.name} isn't an audio file. Add videos under Footage.` : `${wrong[0].file.name} is audio: it was added to Music instead.`, intent === "music" ? "error" : "ok");
      if (intent === "music") return;
      wrong.forEach((p) => (p.intent = "music"));
    }
    setMediaTab(items.every((p) => p.intent === "music") ? "music" : "footage");
    setPendingFiles(items); // ask for the rights confirmation first
  };
  const runUploads = (queue: { key: string; p: Pending }[]) => {
    // two uploads at a time keeps the browser responsive and the disk happy
    let next = 0;
    const worker = async () => {
      while (next < queue.length) {
        const { key, p } = queue[next++];
        const patch = (d: Partial<Uploading>) => setUploads((u) => u.map((x) => (x.key === key ? { ...x, ...d } : x)));
        try {
          // Fast upload: big clips become 1080p H.264 in the browser first (Pro can keep 4K originals)
          if (p.intent === "footage" && !p.fast && wantsFast(p.file, me?.plan === "pro" && keepOriginals())) {
            patch({ stage: "shrinking", progress: 0 });
            const res = await shrink(p.file as File, (f) => patch({ progress: f }));
            p.fast = true; // a retry sends the same (already shrunk) file
            if (res.shrunk) p.file = res.file;
            patch({ stage: "uploading", progress: 0, note: res.shrunk ? `Fast upload: ${fmtBytes((res.file as File).size)} instead of the original` : undefined });
          }
          const r = await uploadFile(id, p.file, (f) => patch({ progress: f, stage: "uploading" }), p.intent === "reference" ? "reference" : "footage");
          if (p.intent === "music" && r?.asset?.id) { autoUse.current.add(r.asset.id); saveAuto(); }
          files.current.delete(key);
          setUploads((u) => u.filter((x) => x.key !== key));
          load();
        } catch (e: any) {
          setUploads((u) => u.map((x) => (x.key === key ? { ...x, error: e.message || "Upload failed" } : x)));
        }
      }
    };
    worker();
    worker();
  };
  const startUploads = (list: Pending[]) => {
    setPendingFiles(null);
    askNotifications(); // "your clips are ready" when analysis finishes
    const queue = list.map((p, i) => ({ p, key: `${Date.now()}-${i}-${p.file.name}` }));
    queue.forEach((q) => files.current.set(q.key, q.p));
    setUploads((u) => [...u, ...queue.map((q) => ({ key: q.key, name: q.p.file.name, progress: 0, intent: q.p.intent }))]);
    runUploads(queue);
  };
  const retryUpload = (key: string) => {
    const p = files.current.get(key);
    if (!p) return setUploads((u) => u.filter((x) => x.key !== key));
    setUploads((u) => u.map((x) => (x.key === key ? { ...x, error: undefined, progress: 0 } : x)));
    runUploads([{ key, p }]);
  };
  const dismissUpload = (key: string) => {
    files.current.delete(key);
    setUploads((u) => u.filter((x) => x.key !== key));
  };

  // clips picked before this screen opened ("New video", Share to SEKT) join the usual rights check and queue
  const loaded = !!st;
  useEffect(() => {
    if (!loaded) return;
    const take = () => {
      const waiting = takeHandoff(id);
      if (waiting?.length) addFiles(waiting);
      const draft = takeDraft(id);
      if (draft) setDraft0(draft); // a prompt the visitor typed on the landing page, before they signed up
    };
    take();
    window.addEventListener(HANDOFF_EVENT, take);
    return () => window.removeEventListener(HANDOFF_EVENT, take);
  }, [loaded, id]); // eslint-disable-line react-hooks/exhaustive-deps

  const rename = async () => {
    if (!st || !name.trim() || name === st.project.name) return;
    await api(`/api/projects/${id}`, { method: "PATCH", body: { name: name.trim() } });
    load();
  };

  const activate = async (n: number) => {
    setShowVersions(false);
    await api(`/api/projects/${id}/versions/${n}/activate`, { method: "POST" });
    load();
  };

  useEffect(() => {
    if (st) document.title = `${st.project.name} · SEKT editor`;
    return () => { document.title = "SEKT · AI video editor"; };
  }, [st?.project.name]); // eslint-disable-line react-hooks/exhaustive-deps

  const cur = st?.versions.find((v) => v.number === st.current_version);
  const undoTo = cur && st?.versions.some((v) => v.number === cur.parent) ? cur.parent : 0; // Free trims old versions
  useEffect(() => { // chips under the chat box follow the edit and the selected clip
    if (!st?.current_version) { setChips([]); return; }
    let gone = false;
    api<{ chips: SmartChip[] }>(`/api/projects/${id}/suggestions${selected ? `?selected=${encodeURIComponent(selected)}` : ""}`)
      .then((r) => { if (!gone) setChips(r.chips); }).catch(() => {});
    return () => { gone = true; };
  }, [id, st?.current_version, selected]); // eslint-disable-line react-hooks/exhaustive-deps
  const redoTo = st ? st.versions.filter((v) => v.parent === st.current_version).sort((a, b) => b.number - a.number)[0]?.number ?? 0 : 0;
  const seek = useCallback((t: number) => player.current?.seek(t), []);
  const openMusic = () => { setLayout((l) => ({ ...l, mediaOpen: true })); setMediaTab("music"); setMTab("media"); };

  // keyboard shortcuts (ignored while typing in a field)
  const keys = useRef<(e: KeyboardEvent) => void>(() => {});
  keys.current = (e: KeyboardEvent) => {
    if (!st) return;
    const el = e.target instanceof HTMLElement ? e.target : document.body;
    if (el.closest("input, textarea, select, [contenteditable=true]") || document.querySelector(".overlay")) return;
    const mod = e.metaKey || e.ctrlKey;
    const k = e.key.toLowerCase();
    const p = player.current;
    if (mod && k === "z") {
      e.preventDefault();
      if (e.shiftKey) { if (redoTo) activate(redoTo); } else if (undoTo) activate(undoTo);
    } else if (mod) {
      return;
    } else if (e.key === " " && !el.closest("button, [role=slider]")) {
      e.preventDefault();
      p?.toggle();
    } else if (k === "k") {
      p?.shuttle(0);
    } else if (k === "l") {
      p?.shuttle(1);
    } else if (k === "j") {
      p?.shuttle(-1);
    } else if (e.key === "ArrowLeft" && !el.closest("[role=slider]")) {
      e.preventDefault();
      p?.step(e.shiftKey ? -1 : -1 / 30);
    } else if (e.key === "ArrowRight" && !el.closest("[role=slider]")) {
      e.preventDefault();
      p?.step(e.shiftKey ? 1 : 1 / 30);
    } else if (e.key === "Home") {
      p?.seek(0);
    } else if (e.key === "End") {
      p?.seek(st.total_duration);
    } else if (k === "s" && st.timeline.length) {
      const t = playhead;
      const seg = st.timeline.find((s) => t > s.out_start + 0.15 && t < s.out_start + s.duration - 0.15);
      if (seg) edit([{ op: "split", at: Math.round(t * 100) / 100 }], `Split clip ${st.timeline.indexOf(seg) + 1}`);
    } else if (e.key === "/") {
      e.preventDefault();
      setMTab("chat");
      chatInput.current?.focus();
    } else if (k === "e" && st.current_version) {
      setShowExport(true);
    } else if (k === "m") {
      openMusic();
    } else if (k === "f") {
      const v = document.querySelector(".ed-view");
      if (document.fullscreenElement) document.exitFullscreen().catch(() => {}); else v?.requestFullscreen?.().catch(() => {});
    } else if ((e.key === "Delete" || e.key === "Backspace") && selected && st.timeline.length > 1) {
      e.preventDefault();
      const n = st.timeline.findIndex((x) => x.id === selected) + 1;
      edit([{ op: "delete", segments: [selected] }], `Deleted clip ${n}`);
    } else if (e.key === "Escape") {
      setSelected(null);
      setShowVersions(false);
    } else if (e.key === "?") {
      setShowKeys(true);
    }
  };
  useEffect(() => {
    const h = (e: KeyboardEvent) => keys.current(e);
    window.addEventListener("keydown", h);
    return () => window.removeEventListener("keydown", h);
  }, []);

  // drag the chat's right edge to resize it
  const startResize = (e: React.PointerEvent) => {
    const x0 = e.clientX, w0 = layout.chatW;
    const move = (ev: PointerEvent) => setLayout((l) => ({ ...l, chatW: Math.max(300, Math.min(560, w0 + ev.clientX - x0)) }));
    const up = () => { window.removeEventListener("pointermove", move); window.removeEventListener("pointerup", up); };
    window.addEventListener("pointermove", move);
    window.addEventListener("pointerup", up);
  };

  const messages = useMemo(() => [...(st?.messages ?? []), ...pending], [st, pending]);
  const previewJob = jobs.find((j) => j.kind === "preview");
  const exportJobs = jobs.filter((j) => j.kind === "export");

  if (!st) return <div style={{ height: "100%", display: "grid", placeItems: "center" }}><span className="spinner" /></div>;

  return (
    <div className={`editor ${layout.mediaOpen ? "" : "media-closed"} ${isApp ? "app-editor" : ""}`} data-m={mTab}
      style={{ ["--chat-w" as any]: `${layout.chatW}px` }}
      onDragEnter={(e) => { if (e.dataTransfer.types.includes("Files")) { dragDepth.current++; setDragging(true); } }}
      onDragLeave={() => { dragDepth.current = Math.max(0, dragDepth.current - 1); if (!dragDepth.current) setDragging(false); }}
      onDragOver={(e) => { e.preventDefault(); }}
      onDropCapture={() => { dragDepth.current = 0; setDragging(false); }}
      onDrop={(e) => { e.preventDefault(); dragDepth.current = 0; setDragging(false); if (e.dataTransfer.files?.length) addFiles(e.dataTransfer.files); }}>
      <header className="ed-top">
        <button className="btn sm icon ghost" onClick={() => nav("/")} title="Back to dashboard" aria-label="Back to dashboard"><Icon name="back" /></button>
        <img className="logo" src="/sekt-icon-192.png" alt="" width={22} height={22} />
        <input className="name" value={name} onChange={(e) => setName(e.target.value)} onBlur={rename}
          onKeyDown={(e) => e.key === "Enter" && (e.target as HTMLInputElement).blur()} aria-label="Project name" />
        <span className="top-sep hide-sm" />
        <button className="btn sm icon ghost" disabled={!undoTo} onClick={() => activate(undoTo)} title="Undo (Ctrl/⌘ Z)" aria-label="Undo"><Icon name="undo" size={16} /></button>
        <button className="btn sm icon ghost" disabled={!redoTo} onClick={() => activate(redoTo)} title="Redo (Ctrl/⌘ Shift Z)" aria-label="Redo"><Icon name="redo" size={16} /></button>
        {st.versions.length > 0 && (
          <div className="menu-wrap">
            <button className="btn sm ghost" onClick={() => setShowVersions((s) => !s)} aria-expanded={showVersions} aria-haspopup="menu" title="Version history">
              <span className="tc">v{st.current_version}</span><span className="faint tc hide-sm">· {fmtTime(st.total_duration)}</span><Icon name="chevdown" size={13} />
            </button>
            {showVersions && (
              <>
                <div style={{ position: "fixed", inset: 0, zIndex: 39 }} onClick={() => setShowVersions(false)} />
                <div className="menu vtree-menu" aria-label="Versions">
                  <VersionTree st={st} pid={id!} onActivate={activate} onChanged={load}
                    onCompare={(x, y) => { setShowVersions(false); setComparing([x, y]); }}
                    freeLimit={st.limits?.versions_kept ?? null} />
                </div>
              </>
            )}
          </div>
        )}
        <ActivityBar uploads={uploads} jobs={jobs} />
        {editing && <span className="save-state"><span className="spinner" style={{ width: 12, height: 12 }} /> <span className="hide-sm">Saving</span></span>}
        <div className="grow" />
        <span className="hide-sm"><WalletChip compact /></span>
        <button className="btn sm icon ghost" onClick={openTutorial} title="Show the first-video guide" aria-label="Show the first-video guide"><Icon name="help" size={16} /></button>
        <button className="btn sm icon ghost hide-sm" onClick={() => setShowKeys(true)} title="Keyboard shortcuts (?)" aria-label="Keyboard shortcuts"><Icon name="keyboard" size={16} /></button>
        <button className={`btn sm icon ${layout.mediaOpen ? "on" : "ghost"} hide-sm`} onClick={() => setLayout((l) => ({ ...l, mediaOpen: !l.mediaOpen }))} aria-pressed={layout.mediaOpen} title="Show or hide the media panel" aria-label="Media panel"><Icon name="panel" size={16} /></button>
        <button className="btn sm primary" data-tour="export" onClick={() => setShowExport(true)} disabled={!st.current_version} title="Export (E)">
          <Icon name="download" size={15} /> Export{exportJobs.length > 0 && <span className="tc"> {Math.round(exportJobs[0].progress * 100)}%</span>}
        </button>
      </header>

      <Chat messages={messages} thinking={thinking} onSend={send} onStyle={applyStyle} onTrend={applyTrend} st={st} scope={scope} setScope={setScope}
        onActivate={activate} jobs={jobs} playhead={playhead} onSeek={seek} onEdit={edit} brand={brand} inputRef={chatInput} onChooseStyle={() => setChoosing(true)} initialDraft={asking ? "" : draft0}
        onBuild={build} onReload={load} smart={chips} />
      {comparing && <CompareModal st={st} pid={id!} a={comparing[0]} b={comparing[1]} onClose={() => setComparing(null)} onReload={load} />}

      <Player st={st} previewJob={previewJob} apiRef={player} onTime={setPlayhead} busy={editing || thinking}
        scopeAsset={scope ? st.assets.find((a) => a.id === scope) ?? null : null} onFiles={(f) => addFiles(f, "footage")} onEdit={edit}
        onRender={async (n) => { await api(`/api/projects/${id}/versions/${n}/render`, { method: "POST" }); load(); }} />

      <nav className="ed-mtabs" aria-label="Editor panels">
        {([["chat", "Edit"], ["tl", "Timeline"], ["media", "Media"]] as const).map(([k, label]) => (
          <button key={k} className={`tab ${mTab === k ? "on" : ""}`} aria-pressed={mTab === k} onClick={() => { if (mTab !== k) tap(); setMTab(k); }}>{label}</button>
        ))}
      </nav>

      <Bin onLink={studyLink} onChooseStyle={() => setChoosing(true)} st={st} jobs={jobs} uploads={uploads} scope={scope} setScope={setScope} tab={mediaTab} setTab={setMediaTab} busy={editing || thinking}
        onAsk={(m) => { setMTab("chat"); send(m); }}
        onFiles={addFiles} onRetry={retryUpload} onDismiss={dismissUpload} onEdit={edit}
        onDelete={async (aid) => {
          const a = st.assets.find((x) => x.id === aid);
          const music = a?.kind === "audio";
          if (!(await confirm({ title: music ? "Delete this track?" : "Remove this clip?", body: music ? `${a?.filename ?? "The track"} is deleted. If it's the music of an edit, that edit plays without it.` : `${a?.filename ?? "The clip"} leaves the project. Edits that use it skip it.`, confirm: music ? "Delete" : "Remove", danger: true }))) return;
          await api(`/api/assets/${aid}`, { method: "DELETE" });
          if (scope === aid) setScope(null);
          load();
        }} />

      <Timeline st={st} playhead={playhead} onSeek={seek} selected={selected} onSelect={setSelected}
        onEdit={edit} busy={editing || thinking} onMusic={openMusic} />

      <div className="ed-resize-host" style={{ display: "contents" }}>
        <span className="ed-resize" style={{ left: `calc(${layout.chatW}px - 3px)`, right: "auto", position: "fixed", top: 49, bottom: 0 }}
          onPointerDown={startResize} onDoubleClick={() => setLayout((l) => ({ ...l, chatW: 360 }))} title="Drag to resize · double-click to reset" aria-hidden="true" />
      </div>

      {me?.settings?.tutorial === "active" && (
        <Tutorial st={st} uploads={uploads.length} thinking={thinking} onSend={send} onTab={setMTab} onClose={closeTutorial} />
      )}
      {pendingFiles && <RightsModal files={pendingFiles.map((p) => p.file)} music={pendingFiles.every((p) => p.intent === "music")}
        reference={pendingFiles.every((p) => p.intent === "reference")} limits={st.limits}
        onCancel={() => setPendingFiles(null)} onConfirm={() => startUploads(pendingFiles)} />}
      {dragging && <div className="drop-overlay"><div><Icon name="upload" size={30} /><b>Drop to upload</b><span className="small muted">Videos and photos go to Footage, songs to Music</span></div></div>}
      {choosing && styleView && <StylePicker view={styleView} st={st} busy={thinking || editing} onSave={saveStyle} onClose={() => setChoosing(false)} />}
      {asking && <FirstEdit styleId={st.project.style} draft={draft0} sample={st.project.sample}
        onStyle={(s) => { doneAsking(); setDraft0(""); setMTab("chat"); applyStyle(s); }}
        onSend={(m) => { doneAsking(); setDraft0(""); setMTab("chat"); send(m); }}
        onSkip={doneAsking} />}
      {showKeys && <KeysModal onClose={() => setShowKeys(false)} />}
      {dialog}
      {showExport && <ExportModal st={st} jobs={exportJobs} onClose={() => setShowExport(false)} onChange={load} />}
    </div>
  );
}

const KEYS: [string, string][] = [
  ["Space", "Play / pause"], ["J · K · L", "Rewind · stop · fast forward"], ["← / →", "One frame back / forward"],
  ["Shift ← / →", "One second back / forward"], ["Home / End", "Start / end"], ["S", "Split the clip at the playhead"],
  ["Delete", "Remove the selected clip"], ["Ctrl/⌘ Z", "Undo"], ["Ctrl/⌘ Shift Z", "Redo"],
  ["/", "Type in the chat"], ["↑ / ↓", "Earlier prompts (in the chat box)"], ["M", "Music"], ["F", "Full-screen preview"],
  ["E", "Export"], ["Esc", "Deselect"], ["?", "This list"],
];

function KeysModal({ onClose }: { onClose: () => void }) {
  return (
    <Modal onClose={onClose}>
      <div className="row" style={{ marginBottom: 12 }}>
        <h2 className="grow">Keyboard shortcuts</h2>
        <button className="btn sm icon ghost" onClick={onClose} aria-label="Close"><Icon name="x" /></button>
      </div>
      <div className="keys">{KEYS.map(([k, d]) => <div key={k}><kbd>{k}</kbd><span>{d}</span></div>)}</div>
    </Modal>
  );
}
