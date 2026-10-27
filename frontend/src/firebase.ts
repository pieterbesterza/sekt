import { initializeApp } from "firebase/app";
import {
  GoogleAuthProvider, browserLocalPersistence, createUserWithEmailAndPassword, getAuth, initializeRecaptchaConfig,
  onIdTokenChanged,
  sendEmailVerification, sendPasswordResetEmail, setPersistence, signInWithEmailAndPassword, signInWithPopup,
  signOut, updateProfile, type User,
} from "firebase/auth";
import { firebaseConfig } from "./config";

const app = initializeApp(firebaseConfig);
export const auth = getAuth(app);
setPersistence(auth, browserLocalPersistence).catch(() => {});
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

const continueUrl = () => `${window.location.origin}/`;

export async function emailSignUp(name: string, email: string, password: string) {
  const cred = await createUserWithEmailAndPassword(auth, email, password);
  if (name) await updateProfile(cred.user, { displayName: name });
  return cred.user; // the verify page sends the code (or, if codes are off, Firebase's link)
}

export const emailSignIn = (email: string, password: string) => signInWithEmailAndPassword(auth, email, password);
export const googleSignIn = () => signInWithPopup(auth, new GoogleAuthProvider());
export const resetPassword = (email: string) => sendPasswordResetEmail(auth, email, { url: continueUrl() });
export const sendVerificationLink = () =>
  auth.currentUser ? sendEmailVerification(auth.currentUser, { url: continueUrl() }) : Promise.resolve();
export const logOut = async () => {
  try {
    localStorage.removeItem("sekt_dev_token");
  } catch {
    /* ignore */
  }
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
  };
  return map[code] || e?.message || "Something went wrong.";
}
