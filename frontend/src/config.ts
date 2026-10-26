// Public client configuration. Firebase web config values are identifiers, not secrets (access is enforced by
// Firebase Auth + our API), so they live in the bundle.
export const firebaseConfig = {
  apiKey: "AIzaSyB_8iaoDSlVwNRya52mJNx5O2I6IMu_u10",
  authDomain: "sekt-ai.firebaseapp.com",
  projectId: "sekt-ai",
  storageBucket: "sekt-ai.firebasestorage.app",
  messagingSenderId: "210932987987",
  appId: "1:210932987987:web:3d26efd58ef990eac6aea6",
};

// Where the API lives. Empty = same origin (local development, where FastAPI serves the app).
export const API_BASE: string = (import.meta.env.VITE_API_BASE as string | undefined) ?? "";

export const BRAND = {
  name: "SEKT",
  company: "Techlinx Business Solutions (Pty) Ltd",
  domain: "sektvideo.com",
  support: "support@sektvideo.com",
  privacy: "privacy@sektvideo.com",
  legal: "legal@sektvideo.com",
  copyright: "copyright@sektvideo.com",
};
