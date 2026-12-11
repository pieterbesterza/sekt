"""Create SEKT's products in Dodo Payments (test or live mode). Safe to run again: products that already exist
(matched by metadata.sekt) are left alone, so this only ever adds what's missing.

    SEKT_PAY_MODE=sandbox SEKT_DODO_API_KEY=$(gcloud secrets versions access latest --secret dodo-test-api-key) \\
        python -m app.dodo_catalog
"""
from __future__ import annotations

from . import credits, dodo
from .plans import PLANS


def cents(usd: float) -> int:
    return round(usd * 100)


def wanted() -> list[dict]:
    """Every SEKT product: each plan monthly and yearly (Dodo has one price per product), credit packs one-off."""
    out = []
    for pid in ("creator", "pro"):
        p = PLANS[pid]
        for period, usd in (("month", p.price_month), ("year", p.price_year)):
            unit = "Month" if period == "month" else "Year"
            out.append({"key": f"{pid}:{period}", "usd": usd,
                        "name": f"SEKT {p.name} ({'monthly' if period == 'month' else 'yearly'})",
                        "description": f"{p.tagline} Billed {'monthly' if period == 'month' else 'yearly'}.",
                        "tax_category": "saas",
                        "price": {"type": "recurring_price", "currency": "USD", "price": cents(usd), "discount": 0,
                                  "purchasing_power_parity": False, "tax_inclusive": False,
                                  "payment_frequency_count": 1, "payment_frequency_interval": unit,
                                  "subscription_period_count": 10, "subscription_period_interval": "Year"}})
    for k, pack in credits.PACKS.items():
        out.append({"key": f"pack:{k}", "usd": pack["usd"], "name": f"SEKT {pack['credits']} AI credits",
                    "description": "A one-off pack of AI edit credits. Bought credits don't expire.",
                    "tax_category": "saas",
                    "price": {"type": "one_time_price", "currency": "USD", "price": cents(pack["usd"]), "discount": 0,
                              "purchasing_power_parity": False, "tax_inclusive": False}})
    return out


def sync() -> list[str]:
    have = dodo.products(refresh=True)
    done = []
    for w in wanted():
        if w["key"] in have:
            price = have[w["key"]].get("price")
            if price is not None and price != cents(w["usd"]):
                done.append(f"WARNING {w['key']} is {price} cents in Dodo, SEKT says {cents(w['usd'])}: "
                            "archive it in Dodo and run this again")
            continue
        p = dodo.api("POST", "/products", {"name": w["name"], "description": w["description"],
                                           "tax_category": w["tax_category"], "price": w["price"],
                                           "metadata": {"sekt": w["key"]}})
        done.append(f"product {w['key']} ${w['usd']} -> {p['product_id']}")
    dodo.products(refresh=True)
    return done


if __name__ == "__main__":
    from .config import settings
    print(f"Dodo {'live' if settings.pay_mode == 'live' else 'test'} mode")
    for line in sync() or ["Nothing to do: every product already exists."]:
        print(" ", line)
