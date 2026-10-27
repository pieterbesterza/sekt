import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { useNavigate, useParams } from "react-router-dom";
import { api, uploadFile } from "../api";
import { useApp } from "../App";
import { Icon } from "../components/Icon";
import Bin from "../editor/Bin";
import Chat from "../editor/Chat";
import ExportModal from "../editor/ExportModal";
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
  const [binOpen, setBinOpen] = useState(true);
  const [name, setName] = useState("");
  const [playhead, setPlayhead] = useState(0);
  const seekRef = useRef<(t: number) => void>(() => {});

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

  const messages = useMemo(() => [...(st?.messages ?? []), ...pending], [st, pending]);
  const previewJob = jobs.find((j) => j.kind === "preview");
  const exportJobs = jobs.filter((j) => j.kind === "export");

  if (!st) return <div className="editor" style={{ placeItems: "center", display: "grid" }}><span className="spinner" /></div>;

  return (
    <div className="editor"
      onDragOver={(e) => { e.preventDefault(); }}
      onDrop={(e) => { e.preventDefault(); if (e.dataTransfer.files?.length) addFiles(e.dataTransfer.files); }}>
      <div className="glass ed-top">
        <button className="btn sm icon ghost" onClick={() => nav("/")} title="Back to dashboard"><Icon name="back" /></button>
        <img src="/favicon.svg" alt="" width={24} height={24} />
        <input className="name" value={name} onChange={(e) => setName(e.target.value)} onBlur={rename}
          onKeyDown={(e) => e.key === "Enter" && (e.target as HTMLInputElement).blur()} aria-label="Project name" />
        <span className="chip">{st.assets.length} clip{st.assets.length === 1 ? "" : "s"}</span>
        {st.current_version > 0 && <span className="chip violet">v{st.current_version} · {Math.round(st.total_duration)}s</span>}
        {me?.credits && <span className="chip" title="AI credits: 1 per AI edit, 2 with Opus. Instant edits and styles are free."><Icon name="wand" size={12} /> {me.credits.total} credits</span>}
        <div className="grow" />
        {exportJobs.length > 0 && <span className="chip cyan"><span className="spinner" style={{ width: 11, height: 11 }} /> Exporting {Math.round(exportJobs[0].progress * 100)}%</span>}
        <button className="btn sm" onClick={() => setBinOpen((b) => !b)} title="Toggle media bin"><Icon name="panel" size={16} /> Media</button>
        <button className="btn sm primary" onClick={() => setShowExport(true)} disabled={!st.current_version}><Icon name="download" size={15} /> Export</button>
      </div>

      <div className={`ed-body ${binOpen ? "bin-open-sm" : "bin-closed"}`}>
        <Chat messages={messages} thinking={thinking} onSend={send} onStyle={applyStyle} st={st} scope={scope} setScope={setScope}
          onActivate={activate} jobs={jobs} />
        <div className="stage">
          <Stage st={st} previewJob={previewJob} onActivate={activate} seekRef={seekRef} onTime={setPlayhead}
            scopeAsset={scope ? st.assets.find((a) => a.id === scope) ?? null : null} onFiles={addFiles}
            onRender={async (n) => { await api(`/api/projects/${id}/versions/${n}/render`, { method: "POST" }); load(); }} />
          <Timeline st={st} playhead={playhead} onSeek={(t) => seekRef.current(t)} />
        </div>
        <Bin st={st} jobs={jobs} uploads={uploads} scope={scope} setScope={setScope} onFiles={addFiles}
          onDelete={async (aid) => {
            if (!window.confirm("Remove this clip from the project?")) return;
            await api(`/api/assets/${aid}`, { method: "DELETE" });
            if (scope === aid) setScope(null);
            load();
          }} />
      </div>
      {pendingFiles && <RightsModal files={pendingFiles} limits={st.limits} onCancel={() => setPendingFiles(null)} onConfirm={() => startUploads(pendingFiles)} />}
      {showExport && <ExportModal st={st} jobs={exportJobs} onClose={() => setShowExport(false)} onChange={load} />}
    </div>
  );
}
