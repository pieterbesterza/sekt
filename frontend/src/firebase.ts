import { initializeApp } from "firebase/app";
import {
  GoogleAuthProvider, browserLocalPersistence, createUserWithEmailAndPassword, getAuth, indexedDBLocalPersistence,
  initializeAuth, initializeRecaptchaConfig, onIdTokenChanged, signInWithCredential,
  getRedirectResult, sendEmailVerification, sendPasswordResetEmail, setPersistence, signInWithEmailAndPassword,
  signInWithPopup, signInWithRedirect,
  signOut, updateProfile, type User,
} from "firebase/auth";
import { firebaseConfig } from "./config";
import { PUBLIC_ORIGIN, isApp, nativeGoogleIdToken, nativeSignOut } from "./native";

const app = initializeApp(firebaseConfig);
// The Android app has no popups or redirects (Google sign-in is native, see googleSignIn), so it skips the
// redirect machinery, which would otherwise load a hidden frame from firebaseapp.com on every start.
export const auth = isApp ? initializeAuth(app, { persistence: indexedDBLocalPersistence }) : getAuth(app);
if (!isApp) setPersistence(auth, browserLocalPersistence).catch(() => {});
// Bot check on email sign-up and sign-in (reCAPTCHA Enterprise, enforced by Identity Platform). Loaded up front so
// the first attempt isn't rejected; a failure here just means the SDK fetches it on demand.
initializeRecaptchaConfig(auth).catch(() => {});

// Local development only: the test scripts sign in with a fake token that the server accepts only when it runs with
// SEKT_AUTH=test (never in production). Ignored on any non-localhost host.
const isLocal = ["localhost", "127.0.0.1"].includes(window.location.hostname);
function devToken(): string | null {
  if (!isLocal) return null;
  try {
    return localStorage.getItem("sekt_dev_token");
  } catch {
    return null;
  }
}

export async function idToken(): Promise<string | null> {
  const dev = devToken();
  if (dev) return dev;
  return auth.currentUser ? auth.currentUser.getIdToken() : null;
}

export function onAuth(cb: (u: User | null) => void) {
  if (devToken()) {
    cb({ uid: "dev" } as User);
    return () => {};
  }
  return onIdTokenChanged(auth, cb);
}

const continueUrl = () => `${PUBLIC_ORIGIN}/`; // email links open on the website, also from the app

export async function emailSignUp(name: string, email: string, password: string) {
  const cred = await createUserWithEmailAndPassword(auth, email, password);
  if (name) await updateProfile(cred.user, { displayName: name });
  return cred.user; // the verify page sends the code (or, if codes are off, Firebase's link)
}

export const emailSignIn = (email: string, password: string) => signInWithEmailAndPassword(auth, email, password);
// ---- Google sign-in. Phones get a full-page redirect (mobile browsers block or lose popups); desktops get a popup,
// falling back to the redirect if the popup is blocked. The redirect only works reliably when the sign-in handler is
// on our own domain (sektvideo.com), because browsers block the third-party storage it would otherwise need.
const ua = navigator.userAgent;
export const isMobile = /Android|iPhone|iPad|iPod|Mobile/i.test(ua) || (/Macintosh/.test(ua) && navigator.maxTouchPoints > 1);
export const inAppBrowser = !isApp && /FBAN|FBAV|FB_IAB|Instagram|Line\/|MicroMessenger|TikTok|BytedanceWebview|Snapchat|LinkedInApp|; wv\)/i.test(ua);
const canRedirect = auth.config.authDomain === window.location.hostname || isLocal;

const googleProvider = () => {
  const p = new GoogleAuthProvider();
  p.setCustomParameters({ prompt: "select_account" });
  return p;
};

export async function googleSignIn() {
  if (isApp) return signInWithCredential(auth, GoogleAuthProvider.credential(await nativeGoogleIdToken()));
  if (isMobile && canRedirect) return signInWithRedirect(auth, googleProvider());
  try {
    return await signInWithPopup(auth, googleProvider());
  } catch (e: any) {
    const code = e?.code || "";
    if (canRedirect && ["auth/popup-blocked", "auth/operation-not-supported-in-this-environment",
      "auth/web-storage-unsupported"].includes(code)) return signInWithRedirect(auth, googleProvider());
    throw e;
  }
}

/** Finishes a redirect sign-in when the user comes back from Google. Errors are kept for the sign-in page. */
export const redirectResult: Promise<string | null> = isApp ? Promise.resolve(null) : getRedirectResult(auth)
  .then(() => null)
  .catch((e) => authError(e));
export const resetPassword = (email: string) => sendPasswordResetEmail(auth, email, { url: continueUrl() });
export const sendVerificationLink = () =>
  auth.currentUser ? sendEmailVerification(auth.currentUser, { url: continueUrl() }) : Promise.resolve();
export const logOut = async () => {
  try {
    localStorage.removeItem("sekt_dev_token");
  } catch {
    /* ignore */
  }
  await nativeSignOut();
  await signOut(auth);
  if (isLocal) window.location.assign("/");
};

export async function refreshUser() {
  if (!auth.currentUser) return null;
  await auth.currentUser.reload();
  await auth.currentUser.getIdToken(true); // pick up email_verified in the token
  return auth.currentUser;
}

// Friendly messages for Firebase Auth error codes
export function authError(e: any): string {
  const code: string = e?.code || "";
  const map: Record<string, string> = {
    "auth/invalid-credential": "Wrong email or password.",
    "auth/wrong-password": "Wrong email or password.",
    "auth/user-not-found": "Wrong email or password.",
    "auth/email-already-in-use": "An account with that email already exists. Try signing in.",
    "auth/weak-password": "Please choose a stronger password (at least 8 characters).",
    "auth/invalid-email": "That doesn't look like an email address.",
    "auth/too-many-requests": "Too many attempts. Wait a minute and try again.",
    "auth/popup-closed-by-user": "The Google window was closed before signing in.",
    "auth/network-request-failed": "Network problem. Check your connection.",
    "auth/operation-not-allowed": "This sign-in method isn't switched on yet.",
    "auth/unauthorized-domain": "This web address isn't allowed to sign in yet.",
    "auth/popup-blocked": "Your browser blocked the Google window. Allow pop-ups for this site, or try again.",
    "auth/cancelled-popup-request": "Google sign-in was interrupted. Please try again.",
    "auth/account-exists-with-different-credential": "You already have an account with this email. Sign in with your password first.",
    "auth/user-disabled": "This account has been disabled. Contact support@sektvideo.com.",
    "auth/web-storage-unsupported": "Your browser is blocking storage that sign-in needs. Turn off private mode or try another browser.",
  };
  return map[code] || e?.message || "Something went wrong.";
}
