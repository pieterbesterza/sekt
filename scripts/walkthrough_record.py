"""Record a scripted walkthrough of the local app (SEKT_AUTH=test ./run) as screencast frames plus scene markers.
scripts/walkthrough_edit.py turns them into the finished video.

Usage: .venv/bin/python scripts/walkthrough_record.py OUT_DIR
Drives headless Chrome at 1920x1080 with a visible cursor; uses public-domain clips from samples/raw.
"""
from __future__ import annotations

import asyncio
import base64
import json
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

import websockets

ROOT = Path(__file__).resolve().parents[1]
BASE = "http://127.0.0.1:5077"
W, H = 1920, 1080
USER = "test:Taylor:taylor@example.com"
CLIPS = ["Sunset_on_Eiffel_Tower_in_Paris_Vimeo.webm", "Altocumulus_in_sunset_Galley_Common_2_Jan_2022.webm",
         "Timelapse_Joshua_Tree_Clouds_and_Sunset_Near_West_Entrance.webm", "Grand_Canyon_National_Park_timelapse_from_Yaki_Point.webm",
         "Steens_Mountain_East_Side_33900331335.webm", "Fort_Kochi_Beach.webm"]

CURSOR_JS = r"""
(() => {
  if (window.__cur) return;
  const c = document.createElement('div');
  c.innerHTML = '<svg width="28" height="28" viewBox="0 0 24 24"><path d="M4 2l16 9.5-7 1.6-3.8 6.4z" fill="#fff" stroke="#111" stroke-width="1.6" stroke-linejoin="round"/></svg>';
  Object.assign(c.style, {position: 'fixed', left: '960px', top: '540px', zIndex: 2147483647, pointerEvents: 'none',
    transition: 'left .55s cubic-bezier(.4,0,.2,1), top .55s cubic-bezier(.4,0,.2,1)', filter: 'drop-shadow(0 2px 4px rgba(0,0,0,.5))'});
  const add = () => document.body && !document.body.contains(c) && document.body.appendChild(c);
  add(); new MutationObserver(add).observe(document.documentElement, {childList: true, subtree: true});
  window.__cur = (x, y) => { c.style.left = x + 'px'; c.style.top = y + 'px'; };
  window.__ripple = (x, y) => {
    const r = document.createElement('div');
    Object.assign(r.style, {position: 'fixed', left: (x - 18) + 'px', top: (y - 18) + 'px', width: '36px', height: '36px',
      borderRadius: '50%', border: '3px solid rgba(167,139,250,.95)', zIndex: 2147483646, pointerEvents: 'none',
      transition: 'transform .45s ease, opacity .45s ease'});
    document.body.appendChild(r);
    requestAnimationFrame(() => { r.style.transform = 'scale(1.8)'; r.style.opacity = '0'; });
    setTimeout(() => r.remove(), 600);
  };
  try { localStorage.setItem('sekt-cookie-choice','essential'); } catch (e) {}
})();
"""


class Browser:
    def __init__(self, ws, frames_dir: Path) -> None:
        self.ws, self.n, self.pending = ws, 0, {}
        self.frames_dir = frames_dir
        self.frames: list[tuple[float, str]] = []
        self.scenes: list[dict] = []
        self.cx, self.cy = W / 2, H / 2

    async def reader(self) -> None:
        async for raw in self.ws:
            m = json.loads(raw)
            if "id" in m and m["id"] in self.pending:
                self.pending.pop(m["id"]).set_result(m)
            elif m.get("method") == "Page.screencastFrame":
                p = m["params"]
                name = f"{len(self.frames):06d}.jpg"
                (self.frames_dir / name).write_bytes(base64.b64decode(p["data"]))
                self.frames.append((time.monotonic(), name))
                asyncio.ensure_future(self.call("Page.screencastFrameAck", sessionId=p["sessionId"]))

    async def call(self, method: str, **params):
        self.n += 1
        fut = asyncio.get_event_loop().create_future()
        self.pending[self.n] = fut
        await self.ws.send(json.dumps({"id": self.n, "method": method, "params": params}))
        m = await asyncio.wait_for(fut, 60)
        if "error" in m:
            raise RuntimeError(f"{method}: {m['error']}")
        return m.get("result", {})

    async def js(self, expr: str):
        r = await self.call("Runtime.evaluate", expression=expr, awaitPromise=True, returnByValue=True)
        return r.get("result", {}).get("value")

    # ---- scenes
    def scene(self, name: str, caption: str = "", speed: float = 1.0) -> None:
        now = time.monotonic()
        if self.scenes and self.scenes[-1].get("end") is None:
            self.scenes[-1]["end"] = now
        self.scenes.append({"name": name, "caption": caption, "speed": speed, "start": now, "end": None})
        print(f"[scene] {name} x{speed}", flush=True)

    def end(self) -> None:
        if self.scenes and self.scenes[-1].get("end") is None:
            self.scenes[-1]["end"] = time.monotonic()

    # ---- actions
    async def goto(self, url: str, wait: float = 2.5) -> None:
        await self.call("Page.navigate", url=url)
        await asyncio.sleep(wait)

    async def wait_for(self, expr: str, timeout: float = 120, every: float = 0.5) -> bool:
        t0 = time.monotonic()
        while time.monotonic() - t0 < timeout:
            if await self.js(f"(async () => !!(await ({expr})))()"):
                return True
            await asyncio.sleep(every)
        print(f"  (timed out waiting for {expr[:70]})", flush=True)
        return False

    async def rect(self, finder: str):
        return await self.js(f"""(() => {{ const el = {finder}; if (!el) return null; el.scrollIntoView({{block: 'nearest'}});
            const r = el.getBoundingClientRect(); return [r.x + r.width / 2, r.y + r.height / 2]; }})()""")

    async def move(self, finder: str, pause: float = 0.65) -> list | None:
        pos = await self.rect(finder)
        if not pos:
            print(f"  (not found: {finder[:80]})", flush=True)
            return None
        await self.js(f"window.__cur && window.__cur({pos[0]}, {pos[1]})")
        await self.call("Input.dispatchMouseEvent", type="mouseMoved", x=pos[0], y=pos[1])
        self.cx, self.cy = pos
        await asyncio.sleep(pause)
        return pos

    async def click(self, finder: str, after: float = 0.6) -> bool:
        pos = await self.move(finder)
        if not pos:
            return False
        await self.js(f"window.__ripple && window.__ripple({pos[0]}, {pos[1]})")
        for t in ("mousePressed", "mouseReleased"):
            await self.call("Input.dispatchMouseEvent", type=t, x=pos[0], y=pos[1], button="left", clickCount=1)
        await asyncio.sleep(after)
        return True

    async def type(self, text: str, delay: float = 0.045) -> None:
        for ch in text:
            await self.call("Input.insertText", text=ch)
            await asyncio.sleep(delay)

    async def enter(self) -> None:
        for t in ("keyDown", "keyUp"):
            await self.call("Input.dispatchKeyEvent", type=t, key="Enter", code="Enter", windowsVirtualKeyCode=13)

    async def scroll(self, dy: int, steps: int = 12, pause: float = 0.03) -> None:
        for _ in range(steps):
            await self.call("Input.dispatchMouseEvent", type="mouseWheel", x=self.cx, y=self.cy, deltaX=0,
                            deltaY=dy / steps)
            await asyncio.sleep(pause)


def btn(text: str, scope: str = "document") -> str:
    """JS finder: the first visible, enabled button/link whose text contains `text`."""
    return (f"[...{scope}.querySelectorAll('button,a,[role=button],label')].find(e => e.offsetParent && !e.disabled && "
            f"e.innerText && e.innerText.trim().toLowerCase().includes({json.dumps(text.lower())}))")


async def run(out: Path) -> None:
    frames_dir = out / "frames"
    if frames_dir.exists():
        shutil.rmtree(frames_dir)
    frames_dir.mkdir(parents=True)
    profile = Path(tempfile.mkdtemp(prefix="sekt-rec-"))
    port = 9360
    proc = subprocess.Popen(["google-chrome", "--headless=new", f"--remote-debugging-port={port}",
                             f"--user-data-dir={profile}", f"--window-size={W},{H}", "--hide-scrollbars",
                             "--autoplay-policy=no-user-gesture-required", "--mute-audio", "about:blank"],
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        for _ in range(60):
            try:
                page = next(t for t in json.load(urllib.request.urlopen(f"http://127.0.0.1:{port}/json"))
                            if t["type"] == "page")
                break
            except Exception:  # noqa: BLE001
                time.sleep(0.25)
        async with websockets.connect(page["webSocketDebuggerUrl"], max_size=200_000_000) as ws:
            b = Browser(ws, frames_dir)
            reader = asyncio.ensure_future(b.reader())
            await b.call("Page.enable")
            await b.call("Emulation.setDeviceMetricsOverride", width=W, height=H, deviceScaleFactor=1, mobile=False)
            await b.call("Page.addScriptToEvaluateOnNewDocument", source=CURSOR_JS)
            await b.goto(f"{BASE}/", 1)
            await b.js("localStorage.clear(); localStorage.setItem('sekt-cookie-choice','essential')")
            await b.goto(f"{BASE}/", 3)
            await b.call("Page.startScreencast", format="jpeg", quality=88, maxWidth=W, maxHeight=H, everyNthFrame=1)
            await asyncio.sleep(0.5)

            # 1 landing
            b.scene("landing", "Meet SEKT: an AI video editor for your own footage")
            await asyncio.sleep(2.5)
            await b.move("document.querySelector('.hero h1')", 0.6)
            await b.scroll(700)
            await asyncio.sleep(1.2)
            await b.scroll(-700)
            await asyncio.sleep(0.4)
            await b.click(btn("start free"), 1.5)
            b.scene("signup", "Sign up free with Google or email")
            await asyncio.sleep(1.6)

            # 2 sign in (test token stands in for Google), accept the terms
            await b.js(f"localStorage.setItem('sekt_dev_token', {json.dumps(USER)})")
            await b.goto(f"{BASE}/", 3)
            b.scene("welcome", "Accept the terms once")
            for i in range(2):
                await b.click(f"document.querySelectorAll('.check input')[{i}]", 0.4)
            await b.click(btn("continue"), 2.5)

            # 3 dashboard and a new project with a style
            b.scene("dashboard", "Your dashboard: projects, exports and AI credits")
            await b.move("document.querySelector('.wallet-chip')", 1.2)
            await asyncio.sleep(1)
            await b.click(btn("new project"), 1)
            b.scene("newproject", "Name your project and pick a style")
            await b.click("document.querySelector('.modal input.input')", 0.3)
            await b.type("Golden Hour")
            await asyncio.sleep(0.5)
            await b.move(btn("cinematic"), 0.6)
            await b.click(btn("lifestyle"), 0.9)
            await b.click(btn("create project"), 3)

            # 4 upload
            b.scene("upload", "Drop in your raw clips")
            await b.move("document.querySelector('.player .drop') || document.querySelector('.player')", 0.8)
            doc = await b.call("DOM.getDocument", depth=-1)
            node = await b.call("DOM.querySelector", nodeId=doc["root"]["nodeId"], selector="input[type=file]")
            await b.call("DOM.setFileInputFiles", nodeId=node["nodeId"], files=[str(ROOT / "samples/raw" / c) for c in CLIPS])
            await asyncio.sleep(1.2)
            b.scene("rights", "Confirm you own the footage")
            for i in range(2):
                await b.click(f"document.querySelectorAll('.modal .check input')[{i}]", 0.35)
            await b.click(btn("confirm & upload"), 1)
            b.scene("analysis", "SEKT watches every clip: shots, faces, shake, speech, music beats", speed=8)
            await b.move("document.querySelector('.activity-bar')", 0.5)
            await b.wait_for("document.querySelector('.player video')", timeout=420, every=1)
            b.scene("firstcut", "Minutes later: a first cut in your chosen style")
            await asyncio.sleep(1)
            await b.move("document.querySelector('.player video')", 0.5)
            await asyncio.sleep(4)
            await b.move("document.querySelector('.timeline')", 1.8)

            # 5 AI edit by chat
            b.scene("chat", "Then just say what you want")
            await b.click("document.querySelector('.prompt-box textarea')", 0.4)
            await b.type("Make it 20 seconds and start with the Eiffel Tower sunset. Add a title that says Golden Hour.")
            await asyncio.sleep(0.6)
            await b.enter()
            b.scene("thinking", "The AI plans the edit from your footage", speed=1.5)
            await asyncio.sleep(1)
            await b.wait_for("!document.querySelector('.prompt-box textarea').disabled", timeout=90)
            b.scene("rendering", "The AI plans the edit from your footage", speed=8)
            await b.wait_for("!document.querySelector('.activity-bar') && document.querySelector('.player video')", timeout=180)
            b.scene("aiedit", "Every change is a new version you can undo")
            await asyncio.sleep(1)
            await b.move("[...document.querySelectorAll('.msg.assistant')].pop()", 1.2)
            await b.move("document.querySelector('.player video')", 0.5)
            await asyncio.sleep(3.5)

            # 6 instant edit + before/after
            b.scene("instant", "Simple tweaks are instant and free")
            await b.click("document.querySelector('.prompt-box textarea')", 0.3)
            await b.type("warmer colours")
            await b.enter()
            await asyncio.sleep(1.5)
            b.scene("instant_render", "Simple tweaks are instant and free", speed=8)
            await b.wait_for("!document.querySelector('.activity-bar') && document.querySelector('.player video')", timeout=180)
            b.scene("beforeafter", "Compare before and after")
            await asyncio.sleep(1)
            await b.click(btn("before"), 1.8)
            await b.click(btn("after"), 1.5)

            # 7 export
            b.scene("export", "Export for YouTube, Shorts, TikTok or Reels")
            await b.click(btn("export"), 1.2)
            await b.click(btn("tiktok"), 1)
            b.scene("exporting", "Full 1080p, loudness ready for every platform", speed=14)
            await b.wait_for(f"fetch('/api/dashboard', {{headers: {{Authorization: 'Bearer ' + {json.dumps(USER)}}}}})"
                             ".then(r => r.json()).then(d => d.exports.length && d.exports[0].status === 'done')",
                             timeout=420, every=2)
            b.scene("exports", "Download it and post")
            await b.call("Input.dispatchKeyEvent", type="keyDown", key="Escape", code="Escape", windowsVirtualKeyCode=27)
            await asyncio.sleep(0.3)
            await b.click("document.querySelector('.ed-top button[title=\"Back to dashboard\"]')", 1.5)
            await b.click("[...document.querySelectorAll('.sidebar .nav-item')].find(e => /Exports/.test(e.innerText))", 1.8)
            await b.move("document.querySelector('a[title=\"Download MP4\"]')", 0.8)
            await b.click("document.querySelector('button[title=Watch]')", 4.5)
            await b.call("Input.dispatchKeyEvent", type="keyDown", key="Escape", code="Escape", windowsVirtualKeyCode=27)
            await asyncio.sleep(0.8)

            # 8 wallet and plans
            b.scene("wallet", "Your wallet: AI credits, packs and plan")
            await b.click("document.querySelector('.wallet-chip')", 2.5)
            await b.move(btn("150"), 1.2)
            b.scene("plans", "Start free. Upgrade when you want more")
            await b.click(btn("plans"), 3.5)
            b.end()
            await b.call("Page.stopScreencast")
            await asyncio.sleep(0.5)
            reader.cancel()
            t0 = b.frames[0][0] if b.frames else 0
            (out / "recording.json").write_text(json.dumps({
                "frames": [[t - t0, n] for t, n in b.frames],
                "scenes": [s | {"start": s["start"] - t0, "end": s["end"] - t0} for s in b.scenes]}, indent=1))
            print(f"recorded {len(b.frames)} frames, {len(b.scenes)} scenes", flush=True)
    finally:
        proc.terminate()
        proc.wait(timeout=10)
        shutil.rmtree(profile, ignore_errors=True)


if __name__ == "__main__":
    asyncio.run(run(Path(sys.argv[1] if len(sys.argv) > 1 else ROOT / "samples/runs/walkthrough")))
