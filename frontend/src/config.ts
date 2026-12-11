// Public client configuration. Firebase web config values are identifiers, not secrets (access is enforced by
// Firebase Auth + our API), so they live in the bundle.
// On sektvideo.com the Google sign-in step runs on our own domain (faster popup, shows "sektvideo.com" on Google's
// screen, works in browsers that block third-party storage). Needs .../__/auth/handler on the OAuth client's
// redirect URIs, so it is switched on at build time with VITE_OWN_AUTH_DOMAIN=1.
const OWN_DOMAINS = ["sektvideo.com", "www.sektvideo.com"];
const ownAuth = import.meta.env.VITE_OWN_AUTH_DOMAIN === "1" && OWN_DOMAINS.includes(window.location.hostname);

export const firebaseConfig = {
  apiKey: "AIzaSyB_8iaoDSlVwNRya52mJNx5O2I6IMu_u10",
  authDomain: ownAuth ? window.location.hostname : "sekt-ai.firebaseapp.com",
  projectId: "sekt-ai",
  storageBucket: "sekt-ai.firebasestorage.app",
  messagingSenderId: "210932987987",
  appId: "1:210932987987:web:3d26efd58ef990eac6aea6",
};

// Where the API lives. Empty = same origin (local development, where FastAPI serves the app).
export const API_BASE: string = (import.meta.env.VITE_API_BASE as string | undefined) ?? "";

// Google Ads (loaded only after cookie consent, see consent.ts). The sign-up label comes from the "Sign-up"
// conversion action in Google Ads (Goals → Conversions → the action → Tag setup: send_to "AW-…/<label>").
export const GADS_ID = "AW-18519248545";
export const GADS_SIGNUP_LABEL: string = (import.meta.env.VITE_GADS_SIGNUP_LABEL as string | undefined) || "qn7jCPSv0KsdEKGd1f5E"; // "Sign-up" conversion action
export const GADS_PURCHASE_LABEL = "8qJzCKv9mqAdEKGd1f5E"; // "Purchase" conversion action

export const BRAND = {
  name: "SEKT",
  company: "Techlinx (Pty) Ltd", // registered owner of SEKT (South Africa)
  domain: "sektvideo.com",
  support: "support@sektvideo.com",
  privacy: "privacy@sektvideo.com",
  legal: "legal@sektvideo.com",
  copyright: "copyright@sektvideo.com",
};

// Community links for the Support page. Leave a link empty until the channel exists: it then shows "Coming soon".
export const COMMUNITY = {
  youtube: "https://www.youtube.com/@sekt-it",
  reddit: "https://www.reddit.com/r/sektvideo/",
  instagram: "https://www.instagram.com/sekt_ai/",
};
