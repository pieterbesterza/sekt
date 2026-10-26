"""Screenshots of the local app via headless Chrome (DevTools protocol), using a throwaway profile.

Usage: .venv/bin/python scripts/screenshots.py [--out samples/screens] [--project <id>]
Uses the local test sign-in (run the server with SEKT_AUTH=test) and captures public, dashboard and editor pages.
"""
from __future__ import annotations

import argparse
import asyncio
import base64
import json
import shutil
import subprocess
import tempfile
import time
import urllib.request
from pathlib import Path

import websockets

ROOT = Path(__file__).resolve().parents[1]
BASE = "http://127.0.0.1:5077"


class CDP:
    def __init__(self, ws) -> None:
        self.ws = ws
        self.n = 0

    async def call(self, method: str, **params):
        self.n += 1
        mid = self.n
        await self.ws.send(json.dumps({"id": mid, "method": method, "params": params}))
        while True:
            msg = json.loads(await self.ws.recv())
            if msg.get("id") == mid:
                if "error" in msg:
                    raise RuntimeError(msg["error"])
                return msg.get("result", {})

    async def js(self, expr: str):
        r = await self.call("Runtime.evaluate", expression=expr, awaitPromise=True, returnByValue=True)
        return r.get("result", {}).get("value")

    async def goto(self, url: str, wait: float = 2.5) -> None:
        await self.call("Page.navigate", url=url)
        await asyncio.sleep(wait)

    async def shot(self, path: Path) -> None:
        r = await self.call("Page.captureScreenshot", format="png", captureBeyondViewport=False)
        path.write_bytes(base64.b64decode(r["data"]))
        print("saved", path)


async def run(out: Path, project: str | None, uid: str, w: int, h: int) -> None:
    profile = Path(tempfile.mkdtemp(prefix="m007-chrome-"))
    port = 9339
    proc = subprocess.Popen(["google-chrome", "--headless=new", f"--remote-debugging-port={port}",
                             f"--user-data-dir={profile}", f"--window-size={w},{h}", "--hide-scrollbars",
                             "--autoplay-policy=no-user-gesture-required", "--mute-audio", "about:blank"],
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        for _ in range(50):
            try:
                tabs = json.load(urllib.request.urlopen(f"http://127.0.0.1:{port}/json"))
                page = next(t for t in tabs if t["type"] == "page")
                break
            except Exception:  # noqa: BLE001
                time.sleep(0.2)
        async with websockets.connect(page["webSocketDebuggerUrl"], max_size=50_000_000) as ws:
            c = CDP(ws)
            await c.call("Page.enable")
            await c.call("Emulation.setDeviceMetricsOverride", width=w, height=h, deviceScaleFactor=1, mobile=False)
            await c.goto(f"{BASE}/", 3)
            await c.shot(out / "0_landing.png")
            await c.goto(f"{BASE}/login")
            await c.shot(out / "1_login.png")
            await c.goto(f"{BASE}/legal/terms", 2)
            await c.shot(out / "1b_terms.png")
            # local test sign-in (server must run with SEKT_AUTH=test)
            await c.js(f"localStorage.setItem('sekt_dev_token', {json.dumps('test:' + uid + ':' + uid + '@example.com')})")
            await c.goto(f"{BASE}/", 3.5)
            await c.shot(out / "2_dashboard.png")
            await c.goto(f"{BASE}/exports", 2.5)
            await c.shot(out / "3_exports.png")
            await c.goto(f"{BASE}/settings", 2.5)
            await c.shot(out / "3b_settings.png")
            projects = await c.js(f"fetch('/api/projects', {{headers: {{Authorization: 'Bearer ' + "
                                  f"localStorage.getItem('sekt_dev_token')}}}}).then(r => r.json())") or []
            ids = [project] if project else [p["id"] for p in projects][:2]
            for i, pid in enumerate(ids):
                await c.goto(f"{BASE}/p/{pid}", 5)
                # pause the preview a little way in so the frame is representative
                await c.js("(() => { const v = document.querySelector('video'); if (v) { v.pause(); v.currentTime = Math.min(3, (v.duration||6)/3); } })()")
                await asyncio.sleep(1.5)
                await c.shot(out / f"4_editor_{i + 1}.png")
    finally:
        proc.terminate()
        proc.wait(timeout=10)
        shutil.rmtree(profile, ignore_errors=True)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=str(ROOT / "samples" / "screens"))
    ap.add_argument("--project")
    ap.add_argument("--uid", default="demo")
    ap.add_argument("--size", default="1600x1000")
    a = ap.parse_args()
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    w, h = (int(x) for x in a.size.split("x"))
    asyncio.run(run(out, a.project, a.uid, w, h))


if __name__ == "__main__":
    main()
