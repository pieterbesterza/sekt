import { useState } from "react";
import { useApp } from "../App";
import Modal from "../components/Modal";
import { Icon } from "../components/Icon";
import type { ProjectState, StyleFeature, StyleView } from "./types";

type Props = {
  view: StyleView; st: ProjectState; busy: boolean;
  onSave: (picked: string[], run: boolean) => Promise<void>; onClose: () => void;
};

/** What SEKT found in the studied video, and which parts of it go into this one. Nothing is copied until it's ticked. */
export default function StylePicker({ view, st, busy, onSave, onClose }: Props) {
  const { me, models } = useApp();
  const ready = st.assets.filter((a) => a.kind !== "audio" && a.status === "ready");
  const noSpeech = ready.length > 0 && !ready.some((a) => a.flags.includes("speech"));
  const locked = (f: StyleFeature) => noSpeech && !!f.speech;
  const [picked, setPicked] = useState(() => new Set(view.features
    .filter((f) => !locked(f) && (view.picked ? view.picked.includes(f.id) : true)).map((f) => f.id)));
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState("");
  const price = models.find((m) => m.id === (me as any)?.settings?.model)?.credits ?? 1;
  const run = ready.length > 0;

  const toggle = (id: string) => setPicked((p) => {
    const next = new Set(p);
    if (!next.delete(id)) next.add(id);
    return next;
  });
  const save = async () => {
    setSaving(true);
    setError("");
    try {
      await onSave([...picked], run);
    } catch (e: any) {
      setError(e.message || "That didn't save. Please try again.");
      setSaving(false);
    }
  };

  const edits = view.features.filter((f) => f.kind === "edit");
  const graphics = view.features.filter((f) => f.kind === "graphic");
  const row = (f: StyleFeature) => (
    <label key={f.id} className={`pick ${locked(f) ? "off" : ""}`}>
      <input type="checkbox" checked={picked.has(f.id)} disabled={locked(f)} onChange={() => toggle(f.id)} />
      <span className="pick-txt">
        <b>{f.label}{f.swatch && <i className="pick-swatch" style={{ background: f.swatch }} />}</b>
        <small>{locked(f) ? "Needs a clip with talking in it" : f.detail}</small>
      </span>
    </label>
  );
  return (
    <Modal onClose={onClose} label="Choose what to copy">
      <div className="row" style={{ marginBottom: 8 }}>
        <h2 className="grow">Choose what to copy</h2>
        <button className="btn sm icon ghost" onClick={onClose} aria-label="Close"><Icon name="x" /></button>
      </div>
      <p className="muted small">{view.summary || "I measured how that video is edited. Pick what you want in yours."}</p>
      <h3 className="pick-head">Editing</h3>
      <div className="pick-list">{edits.map(row)}</div>
      {graphics.length > 0 && <>
        <h3 className="pick-head">Graphics</h3>
        <p className="tiny faint">I make my own version of these, in the same style.</p>
        <div className="pick-list">{graphics.map(row)}</div>
      </>}
      <div className="pick-foot">
        {error && <div className="err" role="alert">{error}</div>}
        {!run && <p className="tiny faint">Add a clip and I can use these in your edit.</p>}
        <div className="row" style={{ justifyContent: "flex-end" }}>
          {run && <span className="tiny faint grow">Uses {price} credit{price === 1 ? "" : "s"}</span>}
          <button className="btn ghost" onClick={onClose}>Not now</button>
          <button className="btn primary" onClick={save} disabled={saving || busy || picked.size === 0}>
            {saving ? "Saving…" : run ? "Use in my video" : "Save my choices"}
          </button>
        </div>
      </div>
    </Modal>
  );
}
