"""End-to-end PayFast sandbox test against production: a synthetic user subscribes in the PayFast sandbox (headless
Chrome), PayFast notifies the live API, and the plan must switch on. Cleans up afterwards. No real money moves.

Usage: .venv/bin/python scripts/payfast_sandbox_test.py [--keep] [--step]   (needs gcloud application-default credentials)
"""
from __future__ import annotations

import asyncio
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.request
import uuid
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))
sys.path.insert(0, str(ROOT / "scripts"))
os.environ.setdefault("SEKT_PAYFAST", "sandbox")
for _name, _env in (("merchant-id", "SEKT_PAYFAST_MERCHANT_ID"), ("merchant-key", "SEKT_PAYFAST_MERCHANT_KEY"),
                    ("passphrase", "SEKT_PAYFAST_PASSPHRASE")):  # your sandbox account, as the API uses it
    os.environ[_env] = subprocess.run(
        ["gcloud", "secrets", "versions", "access", "latest", f"--secret=payfast-sandbox-{_name}",
         f"--project=sekt-ai"], capture_output=True, text=True, check=True).stdout.strip()

import websockets  # noqa: E402
from google.cloud import firestore  # noqa: E402

from app import payfast  # noqa: E402
from screenshots import CDP  # noqa: E402

PROJECT = "sekt-ai"
API = "https://sekt-api-210932987987.us-central1.run.app"
SITE = "https://sektvideo.com"
OUT = ROOT / "samples/runs/payfast"


def now() -> str:
    return datetime.now(timezone.utc).isoformat()


async def pay(fields: dict, url: str) -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    profile = Path(tempfile.mkdtemp(prefix="sekt-pf-"))
    port = 9343
    proc = subprocess.Popen(["google-chrome", "--headless=new", f"--remote-debugging-port={port}",
                             f"--user-data-dir={profile}", "--window-size=1280,1000", "about:blank"],
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        for _ in range(50):
            try:
                page = next(t for t in json.load(urllib.request.urlopen(f"http://127.0.0.1:{port}/json"))
                            if t["type"] == "page")
                break
            except Exception:  # noqa: BLE001
                time.sleep(0.2)
        async with websockets.connect(page["webSocketDebuggerUrl"], max_size=50_000_000) as ws:
            c = CDP(ws)
            await c.call("Page.enable")
            await c.call("Emulation.setDeviceMetricsOverride", width=1280, height=1000, deviceScaleFactor=1,
                         mobile=False)
            await c.js(f"""(() => {{ const f = document.createElement('form'); f.method = 'POST';
                f.action = {json.dumps(url)};
                for (const [k, v] of Object.entries({json.dumps(fields)})) {{
                  const i = document.createElement('input'); i.type = 'hidden'; i.name = k; i.value = v;
                  f.appendChild(i); }}
                document.body.appendChild(f); f.submit(); }})()""")
            await asyncio.sleep(6)
            await c.shot(OUT / "1_checkout.png")
            text = await c.js("document.body.innerText.slice(0, 1500)")
            print("checkout page:", (text or "").replace("\n", " | ")[:600])
            buttons = await c.js("[...document.querySelectorAll('button,input[type=submit],a.btn')]"
                                 ".map(b => (b.innerText || b.value || '').trim()).filter(Boolean)")
            print("buttons:", buttons)
            for label in ("Complete Payment", "Pay Now", "Pay"):
                hit = await c.js(f"""(() => {{ const b = [...document.querySelectorAll('button,input[type=submit]')]
                    .find(b => (b.innerText || b.value || '').trim().startsWith({json.dumps(label)}));
                    if (b) {{ b.click(); return true; }} return false; }})()""")
                if hit:
                    print("clicked", label)
                    break
            await asyncio.sleep(8)
            await c.shot(OUT / "2_after_pay.png")
            print("after pay:", ((await c.js("location.href")) or ""),
                  ((await c.js("document.body.innerText.slice(0, 400)")) or "").replace("\n", " | "))
    finally:
        proc.terminate()
        proc.wait(timeout=10)
        shutil.rmtree(profile, ignore_errors=True)


def main() -> None:
    fs = firestore.Client(project=PROJECT)
    uid, sid = f"pftest-{uuid.uuid4().hex[:8]}", uuid.uuid4().hex
    fs.collection("users").document(uid).set({"email": f"{uid}@example.com", "name": "Sandbox Tester",
                                              "created_at": now(), "plan": "free", "selftest": True})
    fs.collection("subscriptions").document(sid).set({
        "uid": uid, "plan": "creator", "period": "month", "amount": 279, "currency": "ZAR", "status": "pending",
        "mode": "sandbox", "token": None, "created_at": now()})
    try:
        fields = payfast.checkout_fields(
            m_payment_id=sid, amount=279, email=f"{uid}@example.com", name="Sandbox Tester",
            item_name="SEKT Creator (monthly)", return_url=f"{SITE}/settings?billing=done",
            cancel_url=f"{SITE}/pricing?billing=cancelled", notify_url=f"{API}/api/billing/payfast/itn",
            custom={"custom_str1": uid, "custom_str2": "creator", "custom_str3": "month"}, frequency=payfast.MONTHLY)
        asyncio.run(pay(fields, payfast.process_url()))
        for _ in range(30):
            u = fs.collection("users").document(uid).get().to_dict()
            s = fs.collection("subscriptions").document(sid).get().to_dict()
            if u.get("plan") == "creator":
                break
            time.sleep(2)
        pays = [p.to_dict() for p in fs.collection("payments").where("uid", "==", uid).stream()]
        print("user:", {k: u.get(k) for k in ("plan", "plan_until")})
        print("subscription:", {k: s.get(k) for k in ("status", "token", "paid_until")})
        print("payments:", [{k: p.get(k) for k in ("amount_gross", "amount_fee", "amount_net", "mode")} for p in pays])
        if u.get("plan") == "creator" and s.get("status") == "active" and s.get("token"):
            print("SANDBOX PAYMENT PASSED")
            if "--keep" not in sys.argv:
                payfast.cancel_subscription(s["token"])
                print("cancelled the sandbox subscription at PayFast")
        else:
            print("SANDBOX PAYMENT DID NOT ACTIVATE THE PLAN (see samples/runs/payfast/*.png and API logs)")
    finally:
        if "--keep" not in sys.argv:
            fs.collection("users").document(uid).delete()
            fs.collection("subscriptions").document(sid).delete()
            for p in fs.collection("payments").where("uid", "==", uid).stream():
                p.reference.delete()
            print("cleaned up test documents")


if __name__ == "__main__":
    main()
