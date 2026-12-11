// Fast upload (prompt 03.3): a big clip is turned into a 1080p H.264 MP4 in the browser (WebCodecs, through
// mediabunny) before the resumable upload, so a 2 GB 4K phone clip sends a few hundred MB instead. On by default for
// video over 200 MB on every plan. Pro can keep untouched 4K originals (for 4K exports); the server only makes 4K
// masters on Pro. Anything this can't handle well goes up as the original, as before:
//  - HDR footage (the server tone-maps it; a browser encoder would wash it out)
//  - a codec the browser can't decode, or no WebCodecs at all
//  - clips that are already 1080p H.264, or where the shrunk file wouldn't be clearly smaller
import { isNativeClip, type Uploadable } from "./native";

export const FAST_MIN_BYTES = 200 * 1024 * 1024;
const KEEP_KEY = "sekt-keep-4k-originals";
const MAX_OUT_BYTES = 1.8 * 1024 ** 3; // the result is held in memory: past this, send the original
const BITRATE = 12_000_000; // 1080p at 12 Mbps: well above what the render needs

export function keepOriginals(): boolean {
  try { return localStorage.getItem(KEEP_KEY) === "1"; } catch { return false; }
}
export function setKeepOriginals(on: boolean) {
  try { localStorage.setItem(KEEP_KEY, on ? "1" : "0"); } catch { /* private mode: just this session */ }
}

export function fastUploadSupported(): boolean {
  return typeof window !== "undefined" && "VideoEncoder" in window && "VideoDecoder" in window;
}

/** Whether this file should be shrunk first. `pro4k`: the user is on Pro and asked to keep 4K originals. */
export function wantsFast(file: Uploadable, pro4k: boolean): boolean {
  if (isNativeClip(file) || !fastUploadSupported() || pro4k) return false;
  const f = file as File;
  return f.size > FAST_MIN_BYTES && (f.type.startsWith("video/") || /\.(mp4|m4v|mov|mkv|webm)$/i.test(f.name));
}

export type FastResult = { file: File; shrunk: boolean; reason?: string };

/** A 1080p H.264 copy of `file`, or the original with the reason it was kept. `onProgress` gets 0..1. */
export async function shrink(file: File, onProgress: (f: number) => void, signal?: AbortSignal): Promise<FastResult> {
  const mb = await import("mediabunny");
  const input = new mb.Input({ source: new mb.BlobSource(file), formats: mb.ALL_FORMATS });
  try {
    const video = await input.getPrimaryVideoTrack();
    if (!video) return { file, shrunk: false, reason: "no video track" };
    if (await video.hasHighDynamicRange()) return { file, shrunk: false, reason: "HDR: kept for the server to tone-map" };
    if (!(await video.canDecode())) return { file, shrunk: false, reason: "this browser can't decode the clip" };
    const w = await video.getDisplayWidth();
    const h = await video.getDisplayHeight();
    const codec = await video.getCodec();
    const short = Math.min(w, h);
    if (short <= 1080 && codec === "avc") return { file, shrunk: false, reason: "already 1080p H.264" };
    const seconds = await input.computeDuration();
    if (seconds * (BITRATE + 320_000) / 8 > Math.min(MAX_OUT_BYTES, file.size * 0.85))
      return { file, shrunk: false, reason: "wouldn't be smaller" };
    const scale = Math.min(1, 1080 / short);
    const even = (n: number) => Math.max(2, Math.round((n * scale) / 2) * 2);
    if (!(await mb.canEncodeVideo("avc", { width: even(w), height: even(h), bitrate: BITRATE })))
      return { file, shrunk: false, reason: "this browser can't encode H.264" };

    const target = new mb.BufferTarget();
    const output = new mb.Output({ format: new mb.Mp4OutputFormat({ fastStart: "in-memory" }), target });
    const conv = await mb.Conversion.init({
      input, output, tracks: "primary",
      video: { codec: "avc", width: even(w), height: even(h), fit: "fill", bitrate: BITRATE, forceTranscode: true },
      audio: { codec: "aac", bitrate: 192_000 },
    });
    if (!conv.isValid) return { file, shrunk: false, reason: "this clip's format isn't supported here" };
    conv.onProgress = (p) => onProgress(Math.min(1, p));
    signal?.addEventListener("abort", () => void conv.cancel(), { once: true });
    await conv.execute();
    const buf = target.buffer;
    if (!buf || buf.byteLength >= file.size * 0.9) return { file, shrunk: false, reason: "wouldn't be smaller" };
    const name = file.name.replace(/\.[^.]+$/, "") + ".mp4";
    return { file: new File([buf], name, { type: "video/mp4", lastModified: file.lastModified }), shrunk: true };
  } catch (e) {
    if (signal?.aborted) throw e;
    console.warn("[fast-upload] kept the original:", e);
    return { file, shrunk: false, reason: "couldn't convert it here" };
  } finally {
    input.dispose?.();
  }
}
