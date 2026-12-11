/** Cookie consent and Google Ads measurement.
 *
 * Google's tag (gtag.js) is only loaded after the visitor chooses "Accept" in the cookie notice ("basic" consent
 * mode): with "Essential only", or before any choice, nothing is sent to Google. The choice lives in local storage
 * and can be changed in Settings. We send two events: a sign-up, when a brand-new account accepts the terms, and a
 * purchase, when a confirmed payment shows up for the first time (each payment once, with its dollar value).
 */
import { GADS_ID, GADS_PURCHASE_LABEL, GADS_SIGNUP_LABEL } from "./config";

export type CookieChoice = "ads" | "essential";
const KEY = "sekt-cookie-choice";
const CHANGED = "sekt:cookie-choice";

declare global {
  interface Window { dataLayer?: unknown[]; gtag?: (...args: unknown[]) => void }
}

export function cookieChoice(): CookieChoice | null {
  try {
    const v = localStorage.getItem(KEY);
    return v === "ads" || v === "essential" ? v : null;
  } catch {
    return null;
  }
}

let loaded = false;
function loadTag() {
  if (loaded || !GADS_ID) return;
  loaded = true;
  window.dataLayer = window.dataLayer || [];
  window.gtag = function gtag() { window.dataLayer!.push(arguments); }; // eslint-disable-line prefer-rest-params
  window.gtag("consent", "default", { ad_storage: "granted", ad_user_data: "granted", ad_personalization: "denied",
    analytics_storage: "denied" });
  window.gtag("js", new Date());
  window.gtag("config", GADS_ID);
  const s = document.createElement("script");
  s.async = true;
  s.src = `https://www.googletagmanager.com/gtag/js?id=${GADS_ID}`;
  document.head.appendChild(s);
}

/** Withdrawing consent: tell the loaded tag to stop and remove its cookies. */
function stopTag() {
  window.gtag?.("consent", "update", { ad_storage: "denied", ad_user_data: "denied" });
  for (const c of document.cookie.split(";")) {
    const name = c.split("=")[0].trim();
    if (name.startsWith("_gcl") || name.startsWith("_ga")) {
      for (const domain of ["", `; domain=${location.hostname}`, `; domain=.${location.hostname.replace(/^www\./, "")}`]) {
        document.cookie = `${name}=; Max-Age=0; path=/${domain}`;
      }
    }
  }
}

export function setCookieChoice(choice: CookieChoice) {
  try {
    localStorage.setItem(KEY, choice);
  } catch { /* private mode: the choice holds for this visit */ }
  if (choice === "ads") loadTag();
  else stopTag();
  window.dispatchEvent(new CustomEvent(CHANGED, { detail: choice }));
}

export const onCookieChoice = (cb: (c: CookieChoice) => void) => {
  const h = (e: Event) => cb((e as CustomEvent<CookieChoice>).detail);
  window.addEventListener(CHANGED, h);
  return () => window.removeEventListener(CHANGED, h);
};

/** Call once at start-up: re-loads the tag for visitors who already accepted. */
export function initConsent() {
  if (cookieChoice() === "ads") loadTag();
}

/** A new account was created (reported once, by the server). Only sent with consent. The account id is the
 *  transaction id, so Google Ads counts each sign-up once even if it's reported twice. */
export function trackSignup(uid: string) {
  if (cookieChoice() !== "ads" || !window.gtag) return;
  window.gtag("event", "sign_up", { method: "sekt" });
  if (GADS_SIGNUP_LABEL) {
    window.gtag("event", "conversion", { send_to: `${GADS_ID}/${GADS_SIGNUP_LABEL}`, value: 1.0, currency: "USD",
      transaction_id: `signup-${uid}` });
  }
}

const REPORTED = "sekt-reported-payments";

/** Report payments confirmed in the last day that this browser hasn't reported yet (each one once). */
export function trackNewPayments(payments: { id: string; amount_gross: number; currency?: string; mode?: string; created_at: string }[]) {
  if (cookieChoice() !== "ads" || !window.gtag || !GADS_PURCHASE_LABEL) return;
  let done: string[] = [];
  try {
    done = JSON.parse(localStorage.getItem(REPORTED) || "[]");
  } catch { /* ignore */ }
  const dayAgo = Date.now() - 24 * 3600 * 1000;
  const fresh = payments.filter((p) => p.mode !== "sandbox" && !done.includes(p.id) && Date.parse(p.created_at) > dayAgo);
  for (const p of fresh) {
    window.gtag("event", "conversion", { send_to: `${GADS_ID}/${GADS_PURCHASE_LABEL}`, value: p.amount_gross,
      currency: p.currency || "USD", transaction_id: p.id });
  }
  if (fresh.length) {
    try {
      localStorage.setItem(REPORTED, JSON.stringify([...done, ...fresh.map((p) => p.id)].slice(-50)));
    } catch { /* ignore */ }
  }
}
