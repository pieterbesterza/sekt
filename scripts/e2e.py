"""End-to-end run through the real HTTP API (same calls the web UI makes).

Usage:  .venv/bin/python scripts/e2e.py assemble|talk [--base http://127.0.0.1:5077]
Writes results to samples/runs/<name>/ : run.json (messages, versions, timings), previews and exports.
"""
from __future__ import annotations

import argparse
import json
import shutil
import sys
import time
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parents[1]
RAW = ROOT / "samples" / "raw"

RUNS = {
    "assemble": {
        "project": "Trip montage (E2E)",
        "files": ["Altocumulus_in_sunset_Galley_Common_2_Jan_2022.webm", "Delaneys_Falls.webm", "Fort_Kochi_Beach.webm",
                  "Grand_Canyon_National_Park_timelapse_from_Yaki_Point.webm", "Market_Street_Fremantle.ogv",
                  "Sunset_on_Eiffel_Tower_in_Paris_Vimeo.webm",
                  "Timelapse_Joshua_Tree_Clouds_and_Sunset_Near_West_Entrance.webm",
                  "Santa_Rosa_and_San_Jacinto_Mountains_National_Monument_29552.webm",
                  "Santa_Rosa_and_San_Jacinto_Mountains_National_Monument_29663.webm",
                  "Steens_Mountain_East_Side_33900331335.webm",
                  "Mt_Nimrod_Scenic_Reserve_Waterfall_on_Nimrod_Stream_video.webm"],
        "prompts": [
            "Make a 45-second vertical video from these clips, best shots only, upbeat music cut to the beat, "
            "a title at the start saying 'Wild Places'",
            "shorter, 30 seconds",
            "add captions",
            "warmer colours",
            "undo",
            "export for TikTok",
        ],
    },
    "talk": {
        "project": "Teacher interview (E2E)",
        "files": ["Interview_with_a_Teacher_Glen_Caruso.webm"],
        "prompts": [
            "Remove the ums and pauses, make it vertical with captions",
            "keep only the part about why he loves English literature, under 60 seconds",
            "add a title card at the start saying 'Why I Teach'",
            "export for YouTube Shorts",
        ],
    },
}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("run", choices=RUNS)
    ap.add_argument("--base", default="http://127.0.0.1:5077")
    ap.add_argument("--uid", default="demo")
    args = ap.parse_args()
    cfg = RUNS[args.run]
    out = ROOT / "samples" / "runs" / args.run
    if out.exists():
        shutil.rmtree(out)
    out.mkdir(parents=True)

    # local test sign-in: the server must run with SEKT_AUTH=test
    c = httpx.Client(base_url=args.base, timeout=600,
                     headers={"Authorization": f"Bearer test:{args.uid}:{args.uid}@example.com"})
    me = c.get("/api/me").json()["user"]
    c.post("/api/consent", json={"age_confirmed": True, "accept_terms": True, "accept_privacy": True,
                                 "terms_version": me["terms_version"], "privacy_version": me["privacy_version"]}
           ).raise_for_status()
    log: dict = {"run": args.run, "steps": [], "uploads": [], "analysis": {}}

    pid = c.post("/api/projects", json={"name": cfg["project"]}).json()["id"]
    log["project_id"] = pid
    t0 = time.monotonic()
    for name in cfg["files"]:
        f = RAW / name
        if not f.exists():
            print("  (missing sample, skipped)", name)
            continue
        t = time.monotonic()
        init = c.post(f"/api/projects/{pid}/assets/init", json={
            "filename": name, "size": f.stat().st_size, "content_type": "video/" + f.suffix.lstrip(".").lower(),
            "rights_confirmed": True}).json()
        c.put(init["upload"]["url"], content=f.read_bytes(), headers=init["upload"]["headers"]).raise_for_status()
        r = c.post(f"/api/assets/{init['asset']['id']}/complete")
        if r.status_code >= 400:
            print("  rejected:", name, r.json().get("detail"))
            continue
        log["uploads"].append({"file": name, "seconds": round(time.monotonic() - t, 2), "bytes": f.stat().st_size})
        print(f"uploaded {name} in {time.monotonic() - t:.1f}s")

    # wait for analysis
    while True:
        st = c.get(f"/api/projects/{pid}").json()
        pending = [a for a in st["assets"] if a["status"] in ("uploading", "uploaded", "analyzing")]
        if not pending:
            break
        time.sleep(2)
    log["analysis"]["wall_seconds"] = round(time.monotonic() - t0, 1)

    log["assets"] = [{k: a[k] for k in ("id", "filename", "duration", "width", "height", "flags", "status")}
                     for a in st["assets"]]
    print(f"analysis done in {log['analysis']['wall_seconds']}s:",
          [(a['filename'][:24], a['status'], a['flags']) for a in st["assets"]])

    for prompt in cfg["prompts"]:
        step: dict = {"prompt": prompt}
        t = time.monotonic()
        r = c.post(f"/api/projects/{pid}/chat", json={"message": prompt})
        r.raise_for_status()
        step["chat_seconds"] = round(time.monotonic() - t, 2)
        reply = r.json()["messages"][-1]
        step["reply"] = reply["text"]
        step["data"] = reply["data"]
        print(f"\n> {prompt}\n< {reply['text']}  [{reply['data'].get('source')} {step['chat_seconds']}s"
              f"{' $' + str(reply['data']['cost_usd']) if reply['data'].get('cost_usd') else ''}]")
        for line in reply["data"].get("summary", []):
            print("   •", line)
        # wait for preview / export jobs triggered by this message
        for key in ("preview_job", "export_job"):
            jid = reply["data"].get(key)
            if not jid:
                continue
            while True:
                j = c.get(f"/api/jobs/{jid}").json()
                if j["status"] in ("done", "failed", "canceled"):
                    break
                time.sleep(1)
            step[key.replace("_job", "")] = {"status": j["status"], "result": j["result"], "error": j["error"]}
            print(f"   {key}: {j['status']} {j['result'].get('timings', '')} {j['error'][:300]}")
        st = c.get(f"/api/projects/{pid}").json()
        step["version"] = st["current_version"]
        step["total_duration"] = st["total_duration"]
        step["plan"] = st["plan"]
        step["timeline"] = [{k: s[k] for k in ("clip", "start", "end", "out_start", "duration", "note")}
                            for s in st["timeline"]]
        v = next((v for v in st["versions"] if v["number"] == st["current_version"]), None)
        if v and v["preview"]:
            dest = out / f"v{v['number']}_preview.mp4"
            if not dest.exists():
                dest.write_bytes(c.get(v["preview"], follow_redirects=True).content)
            step["preview_file"] = str(dest.relative_to(ROOT))
        log["steps"].append(step)

    st = c.get(f"/api/projects/{pid}").json()
    for e in st["exports"]:
        while e["status"] not in ("done", "failed", "canceled"):
            time.sleep(2)
            e = next(x for x in c.get(f"/api/projects/{pid}").json()["exports"] if x["id"] == e["id"])
        if e["file"]:
            dest = out / f"export_v{e['version']}_{e['preset']}.mp4"
            dest.write_bytes(c.get(e["file"], follow_redirects=True).content)
            e["local"] = str(dest.relative_to(ROOT))
        log.setdefault("exports", []).append(e)
        print("export:", e["status"], e.get("local"), f"{e['render_seconds']}s")
    (out / "run.json").write_text(json.dumps(log, indent=1))
    print("\nwrote", out / "run.json")


if __name__ == "__main__":
    sys.exit(main())
