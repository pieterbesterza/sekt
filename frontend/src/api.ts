import { LIMIT_EVENT, isPlanLimit } from "./limits";
// API client: Firebase ID token on every call, uploads straight to storage, media link helper.
import { API_BASE } from "./config";
import { idToken } from "./firebase";
import { isApp, isNativeClip, shareTextFile, uploadNative, type Uploadable } from "./native";

export class ApiError extends Error {
  status: number;
  constructor(status: number, message: string) {
    super(message);
    this.status = status;
  }
}

/** An invisible poster: Android's WebView draws a grey play-button placeholder on any video without one. */
export const NO_POSTER = "data:image/gif;base64,R0lGODlhAQABAIAAAAAAAP///yH5BAEAAAAALAAAAAABAAEAAAIBRAA7";

export const abs = (path: string | null | undefined) => (path ? (path.startsWith("http") ? path : API_BASE + path) : "");

export async function api<T = any>(path: string, opts: { method?: string; body?: unknown; raw?: boolean } = {}): Promise<T> {
  const token = await idToken();
  const form = opts.body instanceof FormData; // multipart (e.g. a logo): the browser sets the boundary
  const res = await fetch(abs(path), {
    method: opts.method ?? (opts.body !== undefined ? "POST" : "GET"),
    headers: { ...(form ? {} : { "Content-Type": "application/json" }), ...(token ? { Authorization: `Bearer ${token}` } : {}) },
    body: form ? (opts.body as FormData) : opts.body !== undefined ? JSON.stringify(opts.body) : undefined,
  });
  if (opts.raw && res.ok) return res as unknown as T;
  const text = await res.text();
  const data = text ? safeJson(text) : null;
  if (!res.ok) {
    const detail = data?.detail;
    const msg = typeof detail === "string" ? detail : Array.isArray(detail) ? detail.map((d: any) => d.msg).join("; ") : res.statusText;
    if (isPlanLimit(res.status, msg || "")) window.dispatchEvent(new CustomEvent(LIMIT_EVENT, { detail: msg }));
    throw new ApiError(res.status, msg || "Request failed");
  }
  return data as T;
}

function safeJson(t: string) {
  try {
    return JSON.parse(t);
  } catch {
    return { detail: t.slice(0, 200) };
  }
}

export function put(url: string, file: File, headers: Record<string, string>, onProgress: (f: number) => void) {
  const xhr = new XMLHttpRequest();
  const promise = new Promise<void>((resolve, reject) => {
    xhr.open("PUT", abs(url));
    Object.entries(headers).forEach(([k, v]) => xhr.setRequestHeader(k, v));
    xhr.upload.onprogress = (e) => e.lengthComputable && onProgress(e.loaded / e.total);
    xhr.onload = () => (xhr.status >= 200 && xhr.status < 300 ? resolve() : reject(new ApiError(xhr.status, "Upload failed")));
    xhr.onerror = () => reject(new ApiError(0, "Network error during upload"));
    xhr.onabort = () => reject(new ApiError(0, "Upload canceled"));
    xhr.send(file);
  });
  return { promise, abort: () => xhr.abort() };
}

/** init (rights confirmed) -> bytes straight to storage -> complete (server checks the file by content) */
export async function uploadFile(projectId: string, file: Uploadable, onProgress: (f: number) => void, role: "footage" | "reference" = "footage") {
  const contentType = file.type || guessType(file.name);
  const init = await api<any>(`/api/projects/${projectId}/assets/init`, {
    body: { filename: file.name, size: file.size, content_type: contentType, rights_confirmed: true, role },
  });
  if (isNativeClip(file)) { // shared from another app: streamed by the app itself, straight from the gallery
    if (!init.upload.resumable) throw new ApiError(0, "Uploads from other apps need the online service. Please try again.");
    await uploadNative(file, init.upload.resumable, onProgress);
    return api<any>(`/api/assets/${init.asset.id}/complete`, { method: "POST" });
  }
  const wake = await keepAwake();
  try {
    let done = false;
    if (init.upload.resumable) {
      const st = { landed: false };
      try {
        await resumableUpload(init.upload.resumable, file, onProgress, st);
        done = true;
      } catch (e) {
        if (st.landed) throw e; // failed part-way: starting the whole file again won't help
      } // refused before any bytes landed (a network or browser quirk): the one-request upload below
    }
    if (!done) await put(init.upload.url, file, init.upload.headers, onProgress).promise;
  } finally {
    wake?.release().catch(() => {});
  }
  return api<any>(`/api/assets/${init.asset.id}/complete`, { method: "POST" });
}

// ---- Resumable upload (Cloud Storage session): the file goes in 8 MB chunks, and after a dropped connection we ask
// the session how much arrived and carry on from there. A phone switching networks no longer restarts a 2 GB clip.
const CHUNK = 32 * 256 * 1024; // chunks must be multiples of 256 KiB
const sleep = (ms: number) => new Promise((r) => setTimeout(r, ms));
const online = () => (navigator.onLine ? Promise.resolve() : new Promise<void>((r) => window.addEventListener("online", () => r(), { once: true })));

/** Sends bytes [start, start+body.size) of a total; resolves with the next offset, or total when the file is done. */
function sendChunk(url: string, body: Blob, start: number, total: number, onLoaded: (n: number) => void) {
  return new Promise<number>((resolve, reject) => {
    const xhr = new XMLHttpRequest();
    xhr.open("PUT", url);
    xhr.setRequestHeader("Content-Range", body.size ? `bytes ${start}-${start + body.size - 1}/${total}` : `bytes */${total}`);
    xhr.upload.onprogress = (e) => onLoaded(e.loaded);
    xhr.onload = () => {
      if (xhr.status === 200 || xhr.status === 201) return resolve(total);
      if (xhr.status === 308) {
        // "Range: bytes=0-N" is what the session holds; no header means nothing yet (or it isn't exposed to us,
        // in which case a whole chunk arrived)
        const m = /bytes=0-(\d+)/.exec(xhr.getResponseHeader("Range") || "");
        return resolve(m ? Number(m[1]) + 1 : body.size ? start + body.size : 0);
      }
      reject(new ApiError(xhr.status, xhr.status === 404 || xhr.status === 410 ? "Upload expired. Please try again." : "Upload failed"));
    };
    xhr.onerror = () => reject(new ApiError(0, "Network error during upload"));
    xhr.send(body);
  });
}

async function resumableUpload(url: string, file: File, onProgress: (f: number) => void, st: { landed: boolean }) {
  let offset = 0;
  let failures = 0;
  while (offset < file.size) {
    try {
      const end = Math.min(offset + CHUNK, file.size);
      const from = offset;
      offset = await sendChunk(url, file.slice(from, end), from, file.size, (n) => onProgress((from + n) / file.size));
      st.landed = true;
      failures = 0;
    } catch (e) {
      if (e instanceof ApiError && e.status >= 400 && e.status < 500 && e.status !== 408 && e.status !== 429) throw e;
      if (++failures > (st.landed ? 10 : 2)) throw e;
      await online();
      await sleep(Math.min(30_000, 1000 * 2 ** (failures - 1)));
      try {
        offset = await sendChunk(url, new Blob([]), 0, file.size, () => {}); // where did we get to?
      } catch {
        /* still down: the next loop retries from the same offset */
      }
    }
  }
  onProgress(1);
}

/** Keeps the screen on while uploading (a phone that locks pauses the upload). Not every browser has it. */
async function keepAwake(): Promise<{ release: () => Promise<void> } | null> {
  try {
    return (await (navigator as any).wakeLock?.request("screen")) ?? null;
  } catch {
    return null;
  }
}

function guessType(name: string) {
  const ext = name.split(".").pop()?.toLowerCase() || "";
  if (["mp4", "m4v", "mov", "mkv", "webm", "avi", "3gp", "mts", "ogv"].includes(ext)) return `video/${ext === "mov" ? "quicktime" : ext}`;
  if (["mp3", "wav", "m4a", "aac", "ogg", "flac"].includes(ext)) return `audio/${ext}`;
  if (["jpg", "jpeg", "png", "webp", "heic"].includes(ext)) return `image/${ext === "jpg" ? "jpeg" : ext}`;
  return "video/mp4";
}

export async function downloadJson(path: string, filename: string) {
  const res = await api<Response>(path, { raw: true });
  if (isApp) return shareTextFile(filename, await res.text()); // a WebView can't download: Android's share sheet saves it
  const blob = await res.blob();
  const a = document.createElement("a");
  a.href = URL.createObjectURL(blob);
  a.download = filename;
  a.click();
  setTimeout(() => URL.revokeObjectURL(a.href), 5000);
}

export function fmtTime(sec: number): string {
  if (!isFinite(sec) || sec < 0) sec = 0;
  const m = Math.floor(sec / 60);
  const s = sec - m * 60;
  return `${m}:${s < 10 ? "0" : ""}${s.toFixed(sec < 60 && sec % 1 ? 1 : 0)}`;
}

export function fmtDur(sec: number): string {
  if (!sec) return "0s";
  if (sec < 60) return `${sec < 10 ? sec.toFixed(1) : Math.round(sec)}s`;
  const m = Math.floor(sec / 60);
  const s = Math.round(sec % 60);
  return `${m}m ${s.toString().padStart(2, "0")}s`;
}

export function fmtBytes(b: number): string {
  if (b < 1024) return `${b} B`;
  const u = ["KB", "MB", "GB", "TB"];
  let i = -1;
  do {
    b /= 1024;
    i++;
  } while (b >= 1024 && i < u.length - 1);
  return `${b < 10 ? b.toFixed(1) : Math.round(b)} ${u[i]}`;
}

export function timeAgo(iso: string | null): string {
  if (!iso) return "";
  const d = (Date.now() - new Date(iso).getTime()) / 1000;
  if (d < 60) return "just now";
  if (d < 3600) return `${Math.floor(d / 60)}m ago`;
  if (d < 86400) return `${Math.floor(d / 3600)}h ago`;
  return `${Math.floor(d / 86400)}d ago`;
}
