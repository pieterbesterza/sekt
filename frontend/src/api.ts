import { LIMIT_EVENT, isPlanLimit } from "./limits";
// API client: Firebase ID token on every call, uploads straight to storage, media link helper.
import { API_BASE } from "./config";
import { idToken } from "./firebase";

export class ApiError extends Error {
  status: number;
  constructor(status: number, message: string) {
    super(message);
    this.status = status;
  }
}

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

function put(url: string, file: File, headers: Record<string, string>, onProgress: (f: number) => void) {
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

/** init (rights confirmed) -> PUT bytes directly to storage -> complete (server checks the file by content) */
export async function uploadFile(projectId: string, file: File, onProgress: (f: number) => void) {
  const contentType = file.type || guessType(file.name);
  const init = await api<any>(`/api/projects/${projectId}/assets/init`, {
    body: { filename: file.name, size: file.size, content_type: contentType, rights_confirmed: true },
  });
  await put(init.upload.url, file, init.upload.headers, onProgress).promise;
  return api<any>(`/api/assets/${init.asset.id}/complete`, { method: "POST" });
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
