import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { useNavigate, useParams } from "react-router-dom";
import { api, uploadFile } from "../api";
import { useApp } from "../App";
import { useConfirm } from "../components/Confirm";
import { Icon } from "../components/Icon";
import Modal from "../components/Modal";
import { WalletChip } from "../wallet/Wallet";
import ActivityBar from "../editor/ActivityBar";
import Bin from "../editor/Bin";
import Chat from "../editor/Chat";
import ExportModal from "../editor/ExportModal";
import MusicModal from "../editor/MusicModal";
import RightsModal from "../editor/RightsModal";
import Stage from "../editor/Stage";
import Timeline from "../editor/Timeline";
import type { Job, Msg, ProjectState } from "../editor/types";

export type Uploading = { key: string; name: string; progress: number; error?: string };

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
  const [showMusic, setShowMusic] = useState(false);
  const [binOpen, setBinOpen] = useState(true);
  const [name, setName] = useState("");
  const [playhead, setPlayhead] = useState(0);
  const seekRef = useRef<(t: number) => void>(() => {});
  const playRef = useRef<() => void>(() => {});
  const [selected, setSelected] = useState<string | null>(null);
  const [editing, setEditing] = useState(false);
  const [dragging, setDragging] = useState(false);
  const dragDepth = useRef(0);
  const [showKeys, setShowKeys] = useState(false);
  const [brand, setBrand] = useState<{ color: string | null; logo: string | null } | null>(null);
  const [dialog, confirm] = useConfirm();

  useEffect(() => {
    api("/api/brand").then(setBrand).catch(() => {});
  }, []);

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

  const send = async (message: string) => {
    if (!message.trim() || thinking) return;
    const temp: Msg = { id: "tmp" + Date.now(), role: "user", text: message, data: { scope_asset_id: scope }, created_at: new Date().toISOString() };
    setPending([temp]);
    setThinking(true);
    try {
      await api(`/api/projects/${id}/chat`, { body: { message, scope_asset_id: scope } });
      await load();
      if (me?.credits) reloadMe(); // the balance may have changed
    } catch (e: any) {
      toast(e.message, "error");
    } finally {
      setPending([]);
      setThinking(false);
    }
  };

  /** Hands-on edits from the timeline, transcript and quick actions: no AI, no credits, one version each. */
  const edit = async (ops: object[], label: string) => {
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
  };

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

  // A style chosen when the project was created is applied as soon as the footage is ready
  const autoStyled = useRef(false);
  useEffect(() => {
    if (!st || autoStyled.current || !st.project.style || st.current_version) return;
    const media = st.assets.filter((a) => a.kind !== "audio");
    if (!media.length || media.some((a) => a.status !== "ready" && a.status !== "failed")) return;
    if (!media.some((a) => a.status === "ready")) return;
    autoStyled.current = true;
    applyStyle(st.project.style);
  }); // eslint-disable-line react-hooks/exhaustive-deps

  const [pendingFiles, setPendingFiles] = useState<File[] | null>(null);
  const addFiles = (files: FileList | File[]) => {
    const list = Array.from(files);
    if (list.length) setPendingFiles(list); // ask for the rights confirmation first
  };
  const startUploads = (list: File[]) => {
    setPendingFiles(null);
    const queue = list.map((f, i) => ({ f, key: `${Date.now()}-${i}-${f.name}` }));
    setUploads((u) => [...u, ...queue.map((q) => ({ key: q.key, name: q.f.name, progress: 0 }))]);
    // two uploads at a time keeps the browser responsive and the disk happy
    let next = 0;
    const worker = async () => {
      while (next < queue.length) {
        const q = queue[next++];
        try {
          await uploadFile(id, q.f, (p) =>
            setUploads((u) => u.map((x) => (x.key === q.key ? { ...x, progress: p } : x))));
          setUploads((u) => u.filter((x) => x.key !== q.key));
          load();
        } catch (e: any) {
          setUploads((u) => u.map((x) => (x.key === q.key ? { ...x, error: e.message } : x)));
          toast(e.message, "error");
        }
      }
    };
    worker();
    worker();
  };

  const rename = async () => {
    if (!st || !name.trim() || name === st.project.name) return;
    await api(`/api/projects/${id}`, { method: "PATCH", body: { name: name.trim() } });
    load();
  };

  const activate = async (n: number) => {
    await api(`/api/projects/${id}/versions/${n}/activate`, { method: "POST" });
    load();
  };

  useEffect(() => {
    if (st) document.title = `${st.project.name} · SEKT editor`;
    return () => { document.title = "SEKT · AI video editor"; };
  }, [st?.project.name]); // eslint-disable-line react-hooks/exhaustive-deps

  // keyboard shortcuts (ignored while typing in a field)
  const keys = useRef<(e: KeyboardEvent) => void>(() => {});
  keys.current = (e: KeyboardEvent) => {
    if (!st) return;
    const el = e.target instanceof HTMLElement ? e.target : document.body;
    if (el.closest("input, textarea, select, [contenteditable=true]") || document.querySelector(".overlay")) return;
    const mod = e.metaKey || e.ctrlKey;
    const cur = st.versions.find((v) => v.number === st.current_version);
    if (mod && e.key.toLowerCase() === "z") {
      e.preventDefault();
      if (e.shiftKey) {
        const next = st.versions.filter((v) => v.parent === st.current_version).sort((a, b) => b.number - a.number)[0];
        if (next) activate(next.number);
      } else if (cur?.parent) activate(cur.parent);
    } else if (mod) {
      return;
    } else if (e.key === " " && !el.closest("button, video")) {
      e.preventDefault();
      playRef.current();
    } else if (e.key === "/") {
      e.preventDefault();
      document.getElementById("chat-input")?.focus();
    } else if (e.key.toLowerCase() === "e" && st.current_version) {
      setShowExport(true);
    } else if (e.key.toLowerCase() === "m") {
      setShowMusic(true);
    } else if ((e.key === "Delete" || e.key === "Backspace") && selected && st.timeline.length > 1) {
      e.preventDefault();
      const n = st.timeline.findIndex((x) => x.id === selected) + 1;
      edit([{ op: "delete", segments: [selected] }], `Deleted clip ${n}`);
    } else if (e.key === "Escape") {
      setSelected(null);
    } else if (e.key === "?") {
      setShowKeys(true);
    }
  };
  useEffect(() => {
    const h = (e: KeyboardEvent) => keys.current(e);
    window.addEventListener("keydown", h);
    return () => window.removeEventListener("keydown", h);
  }, []);

  const messages = useMemo(() => [...(st?.messages ?? []), ...pending], [st, pending]);
  const previewJob = jobs.find((j) => j.kind === "preview");
  const exportJobs = jobs.filter((j) => j.kind === "export");

  if (!st) return <div className="editor" style={{ placeItems: "center", display: "grid" }}><span className="spinner" /></div>;

  return (
    <div className="editor"
      onDragEnter={(e) => { if (e.dataTransfer.types.includes("Files")) { dragDepth.current++; setDragging(true); } }}
      onDragLeave={() => { dragDepth.current = Math.max(0, dragDepth.current - 1); if (!dragDepth.current) setDragging(false); }}
      onDragOver={(e) => { e.preventDefault(); }}
      onDrop={(e) => { e.preventDefault(); dragDepth.current = 0; setDragging(false); if (e.dataTransfer.files?.length) addFiles(e.dataTransfer.files); }}>
      <div className="glass ed-top">
        <button className="btn sm icon ghost" onClick={() => nav("/")} title="Back to dashboard"><Icon name="back" /></button>
        <img src="/sekt-icon-192.png" alt="" width={24} height={24} />
        <input className="name" value={name} onChange={(e) => setName(e.target.value)} onBlur={rename}
          onKeyDown={(e) => e.key === "Enter" && (e.target as HTMLInputElement).blur()} aria-label="Project name" />
        <span className="chip">{st.assets.length} clip{st.assets.length === 1 ? "" : "s"}</span>
        {st.current_version > 0 && <span className="chip violet">v{st.current_version} · {Math.round(st.total_duration)}s</span>}
        <WalletChip compact />
        <div className="grow" />
        {exportJobs.length > 0 && <span className="chip cyan"><span className="spinner" style={{ width: 11, height: 11 }} /> Exporting {Math.round(exportJobs[0].progress * 100)}%</span>}
        <button className="btn sm icon ghost hide-sm" onClick={() => setShowKeys(true)} title="Keyboard shortcuts (?)" aria-label="Keyboard shortcuts">?</button>
        <button className="btn sm" onClick={() => setShowMusic(true)} title="Music: your own tracks or the library"><Icon name="music" size={15} /><span className="hide-sm"> Music</span></button>
        <button className="btn sm" onClick={() => setBinOpen((b) => !b)} title="Toggle media bin"><Icon name="panel" size={16} /> Media</button>
        <button className="btn sm primary" onClick={() => setShowExport(true)} disabled={!st.current_version} title="Export (E)"><Icon name="download" size={15} /> Export</button>
        <ActivityBar uploads={uploads} jobs={jobs} />
      </div>

      <div className={`ed-body ${binOpen ? "bin-open-sm" : "bin-closed"}`}>
        <Chat messages={messages} thinking={thinking} onSend={send} onStyle={applyStyle} st={st} scope={scope} setScope={setScope}
          onActivate={activate} jobs={jobs} playhead={playhead} onSeek={(t) => seekRef.current(t)} onEdit={edit} brand={brand} />
        <div className="stage">
          <Stage st={st} previewJob={previewJob} onActivate={activate} seekRef={seekRef} onTime={setPlayhead}
            scopeAsset={scope ? st.assets.find((a) => a.id === scope) ?? null : null} onFiles={addFiles} playRef={playRef}
            onRender={async (n) => { await api(`/api/projects/${id}/versions/${n}/render`, { method: "POST" }); load(); }} />
          <Timeline st={st} playhead={playhead} onSeek={(t) => seekRef.current(t)} selected={selected} onSelect={setSelected}
            onEdit={edit} busy={editing || thinking} />
        </div>
        <Bin st={st} jobs={jobs} uploads={uploads} scope={scope} setScope={setScope} onFiles={addFiles}
          onDelete={async (aid) => {
            const a = st.assets.find((x) => x.id === aid);
            if (!(await confirm({ title: "Remove this clip?", body: `${a?.filename ?? "The clip"} leaves the project. Edits that use it skip it.`, confirm: "Remove", danger: true }))) return;
            await api(`/api/assets/${aid}`, { method: "DELETE" });
            if (scope === aid) setScope(null);
            load();
          }} />
      </div>
      {pendingFiles && <RightsModal files={pendingFiles} limits={st.limits} onCancel={() => setPendingFiles(null)} onConfirm={() => startUploads(pendingFiles)} />}
      {dragging && <div className="drop-overlay"><div><Icon name="upload" size={34} /><b>Drop clips to upload</b><span className="small muted">Video, photos or music</span></div></div>}
      {showKeys && <KeysModal onClose={() => setShowKeys(false)} />}
      {dialog}
      {showMusic && <MusicModal st={st} busy={editing || thinking} onClose={() => setShowMusic(false)} onEdit={edit} onFiles={addFiles} />}
      {showExport && <ExportModal st={st} jobs={exportJobs} onClose={() => setShowExport(false)} onChange={load} />}
    </div>
  );
}

const KEYS: [string, string][] = [
  ["Space", "Play / pause"], ["Ctrl/⌘ Z", "Undo (previous version)"], ["Ctrl/⌘ Shift Z", "Redo"],
  ["/", "Type in the chat"], ["↑ / ↓", "Earlier prompts (in the chat box)"], ["Click a clip", "Select it on the timeline"],
  ["Delete", "Remove the selected clip"], ["Esc", "Deselect / leave the chat box"], ["E", "Export"], ["M", "Music"], ["?", "This list"],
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
