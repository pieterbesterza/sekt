// The Android app (Capacitor): the same React app runs in a WebView, and these are the places where a phone needs
// the operating system instead of the browser. On the website every function here falls back to the web behaviour.
// Plugins are imported on demand so the website never downloads them.
import { Capacitor, registerPlugin, type PluginListenerHandle } from "@capacitor/core";

export const isApp = Capacitor.isNativePlatform();

/** The public website, for links people open outside the app (share links, email links, invites). */
export const PUBLIC_ORIGIN = isApp ? "https://sektvideo.com" : window.location.origin;

// The app sits between Android's status and navigation bars instead of drawing under them (the website opts in to
// edge-to-edge with viewport-fit=cover for iPhones), and doesn't pinch-zoom like a web page. Capacitor watches this
// tag and pads the WebView.
if (isApp) {
  document.querySelector('meta[name="viewport"]')?.setAttribute("content",
    "width=device-width, initial-scale=1.0, maximum-scale=1.0, user-scalable=no");
  document.documentElement.classList.add("in-app");
}

let started = false;
export const RESUME_EVENT = "sekt:resume";

/** Back button: go back a page, or leave the app from the first page (Android's convention). */
export async function initApp(navigateBack: () => void, atRoot: () => boolean, go: (path: string) => void) {
  if (!isApp || started) return;
  started = true;
  // no browser long-press menus ("Copy", "Save image", "Open link") outside text fields: an app doesn't have them
  document.addEventListener("contextmenu", (e) => {
    if (!(e.target as HTMLElement)?.closest?.("input, textarea, [contenteditable]")) e.preventDefault();
  });
  const { App } = await import("@capacitor/app");
  // back from the background: pages refresh what changed meanwhile (a render that finished, credits)
  App.addListener("resume", () => window.dispatchEvent(new Event(RESUME_EVENT)));
  // sektvideo.com links (App Links): open that page in the app, whether it was running or the link started it
  const openLink = (url?: string) => {
    if (!url) return;
    try {
      const u = new URL(url);
      if (/(^|\.)sektvideo\.com$/.test(u.hostname)) go(u.pathname + u.search);
    } catch { /* not a URL */ }
  };
  App.addListener("appUrlOpen", ({ url }) => openLink(url));
  App.getLaunchUrl().then((r) => openLink(r?.url)).catch(() => {});
  App.addListener("backButton", ({ canGoBack }) => {
    // an open dialog closes first, the same as pressing Escape on the website
    const modal = document.querySelector(".overlay");
    if (modal) {
      window.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape", bubbles: true }));
      return;
    }
    if (canGoBack && !atRoot()) navigateBack();
    else App.exitApp();
  });
  try {
    const { StatusBar, Style } = await import("@capacitor/status-bar");
    await StatusBar.setStyle({ style: Style.Dark });
  } catch {
    /* cosmetic only */
  }
}

/** Google sign-in with the phone's own account picker; returns the Google ID token for Firebase's web SDK. */
export async function nativeGoogleIdToken(): Promise<string> {
  const { FirebaseAuthentication } = await import("@capacitor-firebase/authentication");
  const r = await FirebaseAuthentication.signInWithGoogle({ skipNativeAuth: true });
  const token = r.credential?.idToken;
  if (!token) throw Object.assign(new Error("Google sign-in was canceled."), { code: "auth/popup-closed-by-user" });
  return token;
}

export async function nativeSignOut() {
  if (!isApp) return;
  try {
    const { FirebaseAuthentication } = await import("@capacitor-firebase/authentication");
    await FirebaseAuthentication.signOut(); // so the next Google sign-in shows the account picker again
  } catch {
    /* not signed in natively */
  }
}

const ALBUM = "SEKT";

/** Downloads a finished video into the app's cache, ready to save or share. */
async function fetchToCache(url: string, filename: string): Promise<string> {
  const [{ Filesystem, Directory }, { FileTransfer }] = await Promise.all([
    import("@capacitor/filesystem"), import("@capacitor/file-transfer")]);
  await Filesystem.mkdir({ path: "exports", directory: Directory.Cache, recursive: true }).catch(() => {}); // exists
  const { uri } = await Filesystem.getUri({ path: `exports/${filename.replace(/[^\w.-]+/g, "_")}`, directory: Directory.Cache });
  const r = await FileTransfer.downloadFile({ url, path: uri });
  if (!r.path) throw new Error("The download didn't finish. Please try again.");
  return r.path;
}

/** Saves a finished video to the phone's gallery, in a "SEKT" album. */
export async function saveVideoToGallery(url: string, filename: string) {
  const { Media } = await import("@capacitor-community/media");
  const path = await fetchToCache(url, filename);
  const albums = (await Media.getAlbums()).albums;
  let album = albums.find((a) => a.name === ALBUM);
  if (!album) {
    await Media.createAlbum({ name: ALBUM });
    album = (await Media.getAlbums()).albums.find((a) => a.name === ALBUM);
  }
  await Media.saveVideo({ path, albumIdentifier: album?.identifier, fileName: filename.replace(/\.mp4$/i, "") });
}

/** Opens Android's share sheet (TikTok, Instagram, YouTube, WhatsApp …) with the video file itself. */
export async function shareVideo(url: string, filename: string, title: string) {
  const { Share } = await import("@capacitor/share");
  const path = await fetchToCache(url, filename);
  await Share.share({ title, files: [path], dialogTitle: "Share your video" });
}

/** A light tap on the phone's vibration motor, for navigation and confirmed actions. Silent where unsupported. */
export function tap(kind: "light" | "success" = "light") {
  if (!isApp) return;
  import("@capacitor/haptics").then(({ Haptics, ImpactStyle, NotificationType }) =>
    kind === "success" ? Haptics.notification({ type: NotificationType.Success }) : Haptics.impact({ style: ImpactStyle.Light }))
    .catch(() => {});
}

// ---- Share to SEKT: clips other apps handed us (see SektMediaPlugin.java), uploaded natively.

/** A clip shared from another app. It has a File's name, size and type, so the upload queue treats it the same. */
export type NativeClip = { uri: string; name: string; size: number; type: string; native: true };
export type Uploadable = File | NativeClip;
export const isNativeClip = (f: Uploadable): f is NativeClip => (f as NativeClip).native === true;

type SektMediaPlugin = {
  pickMedia(): Promise<{ clips: Omit<NativeClip, "native">[] }>;
  takeShared(): Promise<{ clips: Omit<NativeClip, "native">[] }>;
  upload(o: { uri: string; url: string; size: number }): Promise<void>;
  addListener(e: "shared", cb: () => void): Promise<PluginListenerHandle>;
  addListener(e: "progress", cb: (p: { uri: string; sent: number; total: number }) => void): Promise<PluginListenerHandle>;
};
const SektMedia = registerPlugin<SektMediaPlugin>("SektMedia");

/** Clips shared with SEKT that haven't been picked up yet (each is returned once). */
export async function takeShared(): Promise<NativeClip[]> {
  if (!isApp) return [];
  try {
    return (await SektMedia.takeShared()).clips.map((c) => ({ ...c, native: true as const }));
  } catch {
    return [];
  }
}

/** Android's photo picker: the clips upload natively, so they keep going in the background. [] if cancelled. */
export async function pickClips(): Promise<NativeClip[]> {
  askNotifications(); // the upload's progress notification needs it on Android 13+
  return (await SektMedia.pickMedia()).clips.map((c) => ({ ...c, native: true as const }));
}

/** Calls back when clips are shared while the app is already open. */
export function onShared(cb: () => void) {
  if (!isApp) return () => {};
  const h = SektMedia.addListener("shared", cb);
  return () => { h.then((x) => x.remove()); };
}

/** Streams a shared clip from the gallery to a resumable upload session, natively. */
export async function uploadNative(clip: NativeClip, sessionUrl: string, onProgress: (f: number) => void) {
  const h = await SektMedia.addListener("progress", (p) => p.uri === clip.uri && onProgress(p.sent / p.total));
  try {
    await SektMedia.upload({ uri: clip.uri, url: sessionUrl, size: clip.size });
  } finally {
    h.remove();
  }
}

/** Writes a text file (the "Download my data" export) and opens the share sheet so it can be saved or sent. */
export async function shareTextFile(filename: string, text: string) {
  const [{ Filesystem, Directory, Encoding }, { Share }] = await Promise.all([import("@capacitor/filesystem"), import("@capacitor/share")]);
  const { uri } = await Filesystem.writeFile({ path: filename, data: text, directory: Directory.Cache, encoding: Encoding.UTF8 });
  await Share.share({ title: filename, files: [uri], dialogTitle: "Save your data" });
}

// ---- crash and error reports (Firebase Crashlytics). Native crashes are caught by the SDK itself; these are the
// JavaScript errors that would otherwise vanish inside the WebView.
let reporting = false;

export async function initCrashReports(userId?: string) {
  if (!isApp) return;
  const { FirebaseCrashlytics } = await import("@capacitor-firebase/crashlytics");
  if (userId) FirebaseCrashlytics.setUserId({ userId }).catch(() => {}); // the account id only, never an email
  if (reporting) return;
  reporting = true;
  const send = (message: string, stack?: string) => {
    const stacktrace = (stack || "").split("\n").slice(1, 12).map((l) => {
      const m = /at (?:(.+?) )?\(?(.+?):(\d+):\d+\)?$/.exec(l.trim());
      return m ? { functionName: m[1] || "?", fileName: m[2].split("/").pop() || "?", lineNumber: Number(m[3]) } : null;
    }).filter((x): x is { functionName: string; fileName: string; lineNumber: number } => !!x);
    FirebaseCrashlytics.recordException({ message: message.slice(0, 500), stacktrace }).catch(() => {});
  };
  window.addEventListener("error", (e) => send(e.message || "Script error", e.error?.stack));
  window.addEventListener("unhandledrejection", (e) => {
    const r = e.reason;
    if (r?.status) return; // an API answer (401, 429 …) the screen already handles, not a bug
    send(r?.message || String(r), r?.stack);
  });
}

/** Asks once for permission to show notifications (upload progress, "your video is ready"). Android 13+ only asks
 * when we do; earlier versions allow them by default. */
let asked = false;
export async function askNotifications() {
  if (!isApp || asked) return;
  asked = true;
  try {
    const { FirebaseMessaging } = await import("@capacitor-firebase/messaging");
    const { receive } = await FirebaseMessaging.checkPermissions();
    if (receive === "prompt" || receive === "prompt-with-rationale") {
      if ((await FirebaseMessaging.requestPermissions()).receive === "granted") registerPush();
    }
  } catch {
    /* no notifications: everything still works */
  }
}

async function registerPush() {
  try {
    const { FirebaseMessaging } = await import("@capacitor-firebase/messaging");
    const { token } = await FirebaseMessaging.getToken();
    const { api } = await import("./api");
    if (token) await api("/api/account/push-token", { body: { token } });
  } catch {
    /* tried again on the next start */
  }
}

let pushStarted = false;

/** Signed in: the "Finished videos" channel, this device's address for notifications, and opening the project a
 * tapped notification is about. Doesn't ask for permission (that happens at the first upload or export). */
export async function initPush(openProject: (id: string) => void) {
  if (!isApp || pushStarted) return;
  pushStarted = true;
  try {
    const { FirebaseMessaging } = await import("@capacitor-firebase/messaging");
    await FirebaseMessaging.createChannel({ id: "renders", name: "Finished videos", importance: 4,
      description: "When a video, preview or upload you're waiting for is ready" }).catch(() => {});
    FirebaseMessaging.addListener("notificationActionPerformed", (e) => {
      const pid = (e.notification?.data as { project_id?: string } | undefined)?.project_id;
      if (pid) openProject(pid);
    });
    FirebaseMessaging.addListener("tokenReceived", () => registerPush());
    if ((await FirebaseMessaging.checkPermissions()).receive === "granted") registerPush();
  } catch {
    /* no notifications on this device */
  }
}

// ---- Google Play: ask for a rating at a happy moment, offer updates

/** After a video is saved: Google's own rating sheet, at most once every 60 days and only from the second save on
 * (Google also limits how often it really shows). */
export async function maybeAskForReview() {
  if (!isApp) return;
  try {
    const saves = Number(localStorage.getItem("sekt-saves") || "0") + 1;
    localStorage.setItem("sekt-saves", String(saves));
    const last = Number(localStorage.getItem("sekt-review-at") || "0");
    if (saves < 2 || Date.now() - last < 60 * 86400e3) return;
    localStorage.setItem("sekt-review-at", String(Date.now()));
    const { AppReview } = await import("@capawesome/capacitor-app-review");
    await AppReview.requestReview();
  } catch {
    /* storage blocked or not installed from Play: no prompt */
  }
}

export const UPDATE_EVENT = "sekt:update";

/** On start: is a newer version on Google Play? An urgent one (priority 4-5, set when releasing) installs right away;
 * otherwise the app offers it (UPDATE_EVENT) and installs when the person taps Update. */
export async function checkForUpdate() {
  if (!isApp) return;
  try {
    const { AppUpdate, AppUpdateAvailability } = await import("@capawesome/capacitor-app-update");
    const info = await AppUpdate.getAppUpdateInfo();
    if (info.updateAvailability !== AppUpdateAvailability.UPDATE_AVAILABLE) return;
    if ((info.updatePriority ?? 0) >= 4 && info.immediateUpdateAllowed) {
      await AppUpdate.performImmediateUpdate();
      return;
    }
    window.dispatchEvent(new Event(UPDATE_EVENT));
  } catch {
    /* sideloaded builds and phones without Play: nothing to check */
  }
}

export async function installUpdate() {
  const { AppUpdate } = await import("@capawesome/capacitor-app-update");
  try {
    await AppUpdate.performImmediateUpdate();
  } catch {
    await AppUpdate.openAppStore(); // the in-app flow isn't available: the Play listing has the Update button
  }
}
