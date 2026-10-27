import { useEffect, useRef, useState } from "react";
import { abs, fmtDur } from "../api";
import { Icon } from "../components/Icon";
import Modal from "../components/Modal";
import type { ProjectState } from "./types";

type Props = {
  st: ProjectState; busy: boolean; onClose: () => void;
  onEdit: (ops: object[], label: string) => void; onFiles: (files: File[]) => void;
};

/** Pick the background music by hand: your own uploaded tracks or the royalty-free library, plus volume,
 *  ducking under speech and cutting to the beat. Every change is a free, undoable version. */
export default function MusicModal({ st, busy, onClose, onEdit, onFiles }: Props) {
  const fileRef = useRef<HTMLInputElement>(null);
  const audioRef = useRef<HTMLAudioElement | null>(null);
  const [playing, setPlaying] = useState<string | null>(null);
  const m = st.plan?.music ?? {};
  const [volume, setVolume] = useState<number>(m.volume ?? 0.35);
  useEffect(() => setVolume(m.volume ?? 0.35), [m.volume]);
  useEffect(() => () => audioRef.current?.pause(), []);

  const mine = st.assets.filter((a) => a.kind === "audio");
  const current = m.track as string | null;
  const nameOf = (t: string | null) => !t ? "No music"
    : t.startsWith("asset:") ? mine.find((a) => `asset:${a.id}` === t)?.filename ?? "Your track"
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
  const pick = (files: FileList | null) => {
    const list = Array.from(files ?? []).filter((f) => f.type.startsWith("audio/") || /\.(mp3|m4a|wav|aac|ogg|flac)$/i.test(f.name));
    if (list.length) { onFiles(list); onClose(); }
  };

  return (
    <Modal onClose={onClose} wide>
      <div className="row"><Icon name="music" /><h2 className="grow">Music</h2></div>
      <div className="muted small" style={{ margin: "4px 0 14px" }}>Now playing in your edit: <b>{nameOf(current)}</b>. Changes are free and you can undo them.</div>

      {current && (
        <div className="glass music-mix">
          <label className="field grow" style={{ margin: 0 }}>
            <span>Music volume · {Math.round(volume * 100)}%</span>
            <input type="range" min={0.05} max={1} step={0.05} value={volume} disabled={busy}
              onChange={(e) => setVolume(Number(e.target.value))}
              onPointerUp={() => volume !== m.volume && onEdit([{ op: "music", track: current, volume }], `Music volume ${Math.round(volume * 100)}%`)}
              onKeyUp={() => volume !== m.volume && onEdit([{ op: "music", track: current, volume }], `Music volume ${Math.round(volume * 100)}%`)} />
          </label>
          <label className="check"><input type="checkbox" checked={!!m.duck} disabled={busy}
            onChange={(e) => onEdit([{ op: "music", track: current, duck: e.target.checked }], e.target.checked ? "Music ducks under speech" : "Music stays at one volume")} /> <span>Quieter when people talk</span></label>
          <label className="check"><input type="checkbox" checked={!!m.beat_sync} disabled={busy}
            onChange={(e) => onEdit([{ op: "music", track: current, beat_sync: e.target.checked }], e.target.checked ? "Cuts on the beat" : "Cuts off the beat")} /> <span>Cut to the beat</span></label>
          <button className="btn sm ghost danger" disabled={busy} onClick={() => onEdit([{ op: "music", track: "none" }], "Removed the music")}>Remove music</button>
        </div>
      )}

      <div className="modal-scroll col" style={{ gap: 16 }}>
        <section>
          <div className="section-head"><h3>Your music</h3>
            <button className="btn sm" onClick={() => fileRef.current?.click()}><Icon name="upload" size={14} /> Upload a track</button>
          </div>
          <input ref={fileRef} type="file" multiple hidden accept="audio/*,.mp3,.m4a,.wav,.aac,.ogg,.flac" onChange={(e) => { pick(e.target.files); e.target.value = ""; }} />
          {!mine.length ? (
            <div className="music-drop small faint" onClick={() => fileRef.current?.click()}>
              <Icon name="music" size={20} />
              <span>Upload an MP3, M4A or WAV you own or have a licence for. SEKT finds its beat so cuts can land on it.</span>
            </div>
          ) : (
            <div className="music-list">
              {mine.map((a) => {
                const id = `asset:${a.id}`;
                const ready = a.status === "ready";
                return (
                  <div key={a.id} className={`music-row ${current === id ? "on" : ""}`}>
                    <span className="music-ico"><Icon name="music" size={16} /></span>
                    <div className="grow" style={{ minWidth: 0 }}>
                      <div className="ellipsis" style={{ fontWeight: 600 }}>{a.filename}</div>
                      <div className="tiny faint">{ready ? fmtDur(a.duration) : a.status === "failed" ? "Couldn't read this file" : "Analysing…"} · your upload</div>
                    </div>
                    {current === id ? <span className="chip green tiny"><Icon name="check" size={12} /> In use</span>
                      : <button className="btn sm primary" disabled={busy || !ready || !st.current_version} onClick={() => use(id, a.filename)}>Use</button>}
                  </div>
                );
              })}
            </div>
          )}
        </section>

        <section>
          <div className="section-head"><h3>Library</h3><span className="tiny faint">Royalty-free, cleared for YouTube and social</span></div>
          {!st.music.length ? <div className="small faint">No library tracks yet.</div> : (
            <div className="music-list">
              {st.music.map((t) => (
                <div key={t.id} className={`music-row ${current === t.id ? "on" : ""}`}>
                  <button className="btn sm icon ghost" onClick={() => listen(t.id, t.url)} aria-label={playing === t.id ? "Stop" : `Listen to ${t.title}`} title={playing === t.id ? "Stop" : "Listen"}>
                    <Icon name={playing === t.id ? "pause" : "play"} size={15} />
                  </button>
                  <div className="grow" style={{ minWidth: 0 }}>
                    <div className="ellipsis" style={{ fontWeight: 600 }}>{t.title}</div>
                    <div className="tiny faint">{t.moods.join(", ")}{t.bpm ? ` · ${Math.round(t.bpm)} BPM` : ""}</div>
                  </div>
                  {current === t.id ? <span className="chip green tiny"><Icon name="check" size={12} /> In use</span>
                    : <button className="btn sm" disabled={busy || !st.current_version} onClick={() => use(t.id, t.title)}>Use</button>}
                </div>
              ))}
            </div>
          )}
        </section>
      </div>
      {!st.current_version && <div className="tiny faint" style={{ marginTop: 10 }}>Make a first edit (pick a style or ask in the chat), then choose its music here.</div>}
    </Modal>
  );
}
