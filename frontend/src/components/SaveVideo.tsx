import { useState, type ReactNode } from "react";
import { useApp } from "../App";
import { isApp, maybeAskForReview, saveVideoToGallery, shareVideo, tap } from "../native";
import { Icon } from "./Icon";

const fileName = (name: string, version: number) => `${(name || "SEKT video").replace(/[^\w -]+/g, "").trim() || "SEKT video"} v${version}.mp4`;

/** Download on the website; "save to gallery" in the Android app (a WebView can't download a link). */
export function SaveVideo({ url, name, version, className, title, children }: {
  url: string; name: string; version: number; className: string; title?: string; children: ReactNode;
}) {
  const { toast } = useApp();
  const [busy, setBusy] = useState(false);
  if (!isApp) return <a className={className} title={title} href={url}>{children}</a>;
  return (
    <button className={className} title={title ? "Save to gallery" : undefined} disabled={busy} onClick={async () => {
      setBusy(true);
      try {
        await saveVideoToGallery(url, fileName(name, version));
        tap("success");
        toast("Saved to your gallery, in the SEKT album.", "ok");
        maybeAskForReview();
      } catch (e: any) {
        toast(e?.message || "Couldn't save the video.", "error");
      } finally {
        setBusy(false);
      }
    }}>{busy ? <span className="spinner" /> : children}</button>
  );
}

/** App only: hands the video file to Android's share sheet (TikTok, Instagram, WhatsApp …). */
export function SendVideo({ url, name, version, className }: { url: string; name: string; version: number; className: string }) {
  const { toast } = useApp();
  const [busy, setBusy] = useState(false);
  if (!isApp) return null;
  return (
    <button className={className} title="Send to an app" disabled={busy} onClick={async () => {
      setBusy(true);
      try {
        await shareVideo(url, fileName(name, version), name);
      } catch (e: any) {
        if (!/cancel/i.test(e?.message || "")) toast(e?.message || "Couldn't share the video.", "error");
      } finally {
        setBusy(false);
      }
    }}>{busy ? <span className="spinner" /> : <Icon name="send" size={14} />}</button>
  );
}
