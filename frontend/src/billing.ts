import { useEffect, useState } from "react";
import { api } from "./api";
import { isApp } from "./native";

type Checkout = { url: string; fields: Record<string, string> };

/** Website: signed PayFast fields, posted to PayFast (a full-page redirect to its checkout).
 *  Android app: Google Play's purchase sheet (Play rules), verified by our server before anything is granted. */
export async function startCheckout(plan: string, period: "month" | "year") {
  if (isApp) return playBuy(plan, period === "year" ? "yearly" : "monthly");
  postToPayFast(await api<Checkout>("/api/billing/checkout", { body: { plan, period } }));
}

export async function startTopup(pack: string) {
  if (isApp) return playBuy(`credits_${pack}`);
  postToPayFast(await api<Checkout>("/api/billing/topup", { body: { pack } }));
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

export type Pack = { id: string; credits: number; usd: number; zar: number };

function postToPayFast(r: Checkout) {
  const form = document.createElement("form");
  form.method = "POST";
  form.action = r.url;
  for (const [name, value] of Object.entries(r.fields)) {
    const input = document.createElement("input");
    input.type = "hidden";
    input.name = name;
    input.value = value;
    form.appendChild(input);
  }
  document.body.appendChild(form);
  form.submit();
}

export const rand = (n: number) => `R${Math.round(n).toLocaleString("en-ZA").replace(/ |,/g, " ")}`;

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
