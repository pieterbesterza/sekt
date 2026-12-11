import { useEffect, useState } from "react";
import { api } from "./api";
import { isApp } from "./native";

type Checkout = { checkout_url: string; mode: string };
type Switched = { changed: true; plan: string; period: string };
export type CheckoutResult = "paid" | "switched";

/** Website: our server creates a Dodo Payments checkout (product and buyer decided there) and the browser goes to
 *  Dodo's hosted checkout page, which comes back to the wallet. Dodo's signed webhook to our server is what
 *  switches the plan on. An existing subscription is switched in place instead (Dodo charges the difference on the
 *  saved card). Android app: Google Play's purchase sheet (Play rules), verified by our server before anything is
 *  granted. */
export async function startCheckout(plan: string, period: "month" | "year"): Promise<CheckoutResult | void> {
  if (isApp) return playBuy(plan, period === "year" ? "yearly" : "monthly");
  const r = await api<Checkout | Switched>("/api/billing/checkout", { body: { plan, period } });
  if ("changed" in r) return "switched";
  return goToCheckout(r, { kind: "plan", plan });
}

export async function startTopup(pack: string): Promise<CheckoutResult | void> {
  if (isApp) return playBuy(`credits_${pack}`);
  return goToCheckout(await api<Checkout>("/api/billing/topup", { body: { pack } }), { kind: "topup", pack });
}

/** Off to Dodo's checkout page. Only https links on Dodo's own domains are followed. */
function goToCheckout(r: Checkout, what: Omit<PendingCheckout, "at">): Promise<CheckoutResult> {
  const url = new URL(r.checkout_url);
  if (url.protocol !== "https:" || !/(^|\.)dodopayments\.com$/.test(url.hostname)) {
    throw new Error("The checkout link looks wrong. Please try again or contact support.");
  }
  rememberCheckout(what);
  window.location.assign(url.toString());
  return new Promise(() => {}); // the page is leaving; keep the button busy until it does
}

/** Back from Dodo's checkout: Dodo adds ?status=... to the return link. */
export function checkoutFailed(): boolean {
  const status = new URLSearchParams(window.location.search).get("status") || "";
  return /^(failed|cancelled|canceled|requires_payment_method)$/i.test(status);
}

/** What the person paid for at checkout, so the wallet can wait for exactly that when they come back. */
export type PendingCheckout = { kind: "plan" | "topup"; plan?: string; pack?: string; at: number };
const PENDING_KEY = "sekt-checkout";

function rememberCheckout(c: Omit<PendingCheckout, "at">) {
  try { sessionStorage.setItem(PENDING_KEY, JSON.stringify({ ...c, at: Date.now() })); } catch { /* private mode */ }
}

export function takePendingCheckout(): PendingCheckout | null {
  try {
    const raw = sessionStorage.getItem(PENDING_KEY);
    sessionStorage.removeItem(PENDING_KEY);
    const c = raw ? (JSON.parse(raw) as PendingCheckout) : null;
    return c && Date.now() - c.at < 2 * 60 * 60 * 1000 ? c : null;
  } catch { return null; }
}

// ---- Google Play (the Android app)

type PlayInfo = { enabled: boolean; account_id: string; subscriptions: { product_id: string; plans: string[] }[];
  packs: { product_id: string; credits: number }[] };
let playInfo: Promise<PlayInfo> | null = null;
const NO_PLAY: PlayInfo = { enabled: false, account_id: "", subscriptions: [], packs: [] };

/** Whether purchases are open in the app (switched on once the products exist in Play Console). */
export function getPlayInfo(): Promise<PlayInfo> {
  if (!isApp) return Promise.resolve(NO_PLAY);
  playInfo ??= api<PlayInfo>("/api/billing/play").catch(() => { playInfo = null; return NO_PLAY; });
  return playInfo;
}

/** Google Play's own prices, in the buyer's currency: "creator:monthly" / "credits_m" -> "$15.00". */
export async function playPrices(): Promise<Record<string, string>> {
  const info = await getPlayInfo();
  if (!info.enabled) return {};
  const { NativePurchases, PURCHASE_TYPE } = await import("@capgo/native-purchases");
  const out: Record<string, string> = {};
  try {
    const subs = await NativePurchases.getProducts({ productIdentifiers: info.subscriptions.map((x) => x.product_id),
      productType: PURCHASE_TYPE.SUBS });
    for (const p of subs.products) out[`${p.identifier}:${p.planIdentifier ?? ""}`] ??= p.priceString;
    const packs = await NativePurchases.getProducts({ productIdentifiers: info.packs.map((x) => x.product_id),
      productType: PURCHASE_TYPE.INAPP });
    for (const p of packs.products) out[p.identifier] = p.priceString;
  } catch {
    /* Play unreachable: the plan cards keep their USD prices */
  }
  return out;
}

async function playBuy(productId: string, plan?: "monthly" | "yearly") {
  const info = await getPlayInfo();
  if (!info.enabled) throw new Error("Purchases in the app are coming soon.");
  const { NativePurchases, PURCHASE_TYPE } = await import("@capgo/native-purchases");
  const t = await NativePurchases.purchaseProduct({
    productIdentifier: productId, planIdentifier: plan, appAccountToken: info.account_id,
    productType: plan ? PURCHASE_TYPE.SUBS : PURCHASE_TYPE.INAPP,
    isConsumable: false, autoAcknowledgePurchases: false, // our server acknowledges/consumes once it has verified
  });
  if (!t.purchaseToken) throw new Error("Google Play didn't confirm the purchase. You haven't been charged.");
  await api("/api/billing/play/verify", { body: { product_id: productId, purchase_token: t.purchaseToken } });
}

/** Purchases Google knows about that our server hasn't confirmed yet (the app closed mid-purchase, a payment that
 * was pending): verified now, so nobody pays without getting what they bought. */
export async function recoverPlayPurchases(): Promise<number> {
  if (!(await getPlayInfo()).enabled) return 0;
  const { NativePurchases, PURCHASE_TYPE } = await import("@capgo/native-purchases");
  let n = 0;
  for (const productType of [PURCHASE_TYPE.INAPP, PURCHASE_TYPE.SUBS]) {
    try {
      const { purchases } = await NativePurchases.getPurchases({ productType });
      for (const p of purchases) {
        if (p.purchaseToken && (productType === PURCHASE_TYPE.INAPP || !p.isAcknowledged)) {
          await api("/api/billing/play/verify", { body: { product_id: p.productIdentifier, purchase_token: p.purchaseToken } })
            .then(() => n++).catch(() => {});
        }
      }
    } catch {
      /* not signed in to Play on this phone */
    }
  }
  return n;
}

export type Pack = { id: string; credits: number; usd: number };

/** Money as the customer sees it: "$15", "$12.50". Old PayFast receipts were in rand. */
export const money = (n: number, currency = "USD") =>
  currency === "ZAR" ? `R${Math.round(n)}` : `$${Number.isInteger(n) ? n : n.toFixed(2)}`;


/** For the plan and credit pages in the app: whether Play purchases are open, and Play's prices. Confirms any
 * purchase the server hasn't seen yet on the way (then calls onRecovered so the page can refresh). */
export function usePlay(onRecovered?: () => void) {
  const [state, setState] = useState<{ enabled: boolean; prices: Record<string, string> }>({ enabled: false, prices: {} });
  useEffect(() => {
    if (!isApp) return;
    let live = true;
    getPlayInfo().then(async (info) => {
      if (!info.enabled) return;
      const prices = await playPrices();
      if (live) setState({ enabled: true, prices });
      if ((await recoverPlayPurchases()) > 0 && live) onRecovered?.();
    });
    return () => { live = false; };
  }, []); // eslint-disable-line react-hooks/exhaustive-deps
  return state;
}
