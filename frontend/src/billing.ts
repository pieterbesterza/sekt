import { api } from "./api";

/** Ask the server for signed PayFast fields, then post them to PayFast (a full-page redirect to its checkout). */
export async function startCheckout(plan: string, period: "month" | "year") {
  const r = await api<{ url: string; fields: Record<string, string> }>("/api/billing/checkout", { body: { plan, period } });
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
