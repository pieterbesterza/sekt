import { api } from "./api";

type Checkout = { url: string; fields: Record<string, string> };

/** Ask the server for signed PayFast fields, then post them to PayFast (a full-page redirect to its checkout). */
export async function startCheckout(plan: string, period: "month" | "year") {
  postToPayFast(await api<Checkout>("/api/billing/checkout", { body: { plan, period } }));
}

export async function startTopup(pack: string) {
  postToPayFast(await api<Checkout>("/api/billing/topup", { body: { pack } }));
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
