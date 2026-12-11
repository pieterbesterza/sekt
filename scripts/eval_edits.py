"""Edit-quality evals: footage packs x prompts through the real agent, measured on the rendered video.

    .venv/bin/python scripts/eval_edits.py                     # every pack x prompt (10 x 5 = 50 edits)
    .venv/bin/python scripts/eval_edits.py --limit 6           # the first 6 cases (a quick check)
    .venv/bin/python scripts/eval_edits.py --packs talk,travel --rubric

The planner is the same agent the chat endpoint runs (scripts/agent_live.py): the local `claude` CLI by default, or the
API when SEKT_ANTHROPIC_KEY is set (each edit's cost is recorded, and the run stops at --budget dollars). --rubric also
asks Claude to score a contact sheet of every edit (API only; about $0.01 per edit).

Checks per edit (each pass/fail, plus the measured value):
  duration   the render is within 15% of the asked length (when the prompt asks for one)
  hook       something happens in the first 2 s: a cut, text on screen, or a strong opening shot (lint's hook rules)
  black      no black stretch of 0.3 s or more (ffmpeg blackdetect)
  captions   no on-screen text sits in the caption band while captions are on, and no text/graphic overlaps (lint)
  lufs       integrated loudness within 2.5 LU of the plan's target
  beat       with beat-synced music: at least 70% of cuts land within 80 ms of a beat
  rubric     (--rubric) Claude's 1-5 scores for hook, pacing, story and polish; passes at an average of 3.5

Results go to samples/runs/eval/<time>.json; the summary is printed with the change since the previous run.
"""
from __future__ import annotations

import argparse
import base64
import json
import re
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))
sys.path.insert(0, str(ROOT / "scripts"))

import agent_live as live  # noqa: E402
import verify_tools as vt  # noqa: E402
from app import music  # noqa: E402
from app.config import settings  # noqa: E402
from app.media import analyze as an  # noqa: E402
from app.plan.footage import FootageIndex  # noqa: E402
from app.plan.lint import lint  # noqa: E402
from app.plan.schema import EditPlan  # noqa: E402

OUT = ROOT / "samples" / "runs" / "eval"

# Footage packs, built from the analysed sample clips (scripts/verify_tools.py CLIPS). Add clips there to grow them.
PACKS: dict[str, list[str]] = {
    "talk": ["talk"],
    "interview": ["duo"],
    "talk_broll": ["talk", "falls", "sky"],
    "interview_broll": ["duo", "beach"],
    "travel": ["beach", "sky", "falls"],
    "nature": ["falls", "sky"],
    "coast": ["beach", "falls"],
    "mixed": ["talk", "duo", "beach", "sky", "falls"],
    "photo_story": ["photo", "sky", "beach"],
    "two_voices": ["talk", "duo"],
}
PROMPTS = [
    "30-second vertical video of the best moments, cut on the beat",
    "15 second TikTok with a strong hook in the first second and captions",
    "a calm 20 second reel with warm colours",
    "a promo for my page with a call to action at the end, 25 seconds",
    "make it 45 seconds, remove the ums and pauses, add captions",
]
RUBRIC = """You are judging a short-form video edit from a contact sheet (frames left to right, top to bottom, with
timestamps) and the brief. Score each 1-5: hook (does the first frame grab attention), pacing (variety, no dead stretch),
story (does it follow the brief and make sense), polish (framing, text legibility, no glitches). Reply with JSON only:
{"hook": n, "pacing": n, "story": n, "polish": n, "note": "one sentence"}"""


def asked_seconds(prompt: str) -> float | None:
    m = re.search(r"(\d+)[- ]?(?:second|sec|s\b)", prompt)
    return float(m.group(1)) if m else None


def probe_duration(p: Path) -> float:
    r = subprocess.run([settings.ffprobe, "-v", "error", "-show_entries", "format=duration", "-of", "json", str(p)],
                       capture_output=True, text=True, check=True)
    return float(json.loads(r.stdout)["format"]["duration"])


def black_stretches(p: Path) -> list[tuple[float, float]]:
    r = subprocess.run([settings.ffmpeg, "-hide_banner", "-i", str(p), "-vf", "blackdetect=d=0.3:pix_th=0.03:pic_th=0.995", "-an",
                        "-f", "null", "-"], capture_output=True, text=True)
    return [(float(a), float(b)) for a, b in re.findall(r"black_start:([\d.]+) black_end:([\d.]+)", r.stderr)]


def cut_times(plan: EditPlan) -> list[float]:
    return [t0 for _seg, t0 in plan.timeline()][1:]


def caption_clashes(plan: EditPlan) -> list[str]:
    out = [m for m in lint(plan, FootageIndex()) if "overlap" in m or "covers" in m]
    if plan.captions.enabled:
        band = plan.captions.position
        for t in plan.texts:
            pos = t.position or ("bottom" if t.kind == "lower_third" else "center")
            y = t.y if t.y is not None else {"top": .1, "upper": .3, "center": .5, "lower": .7, "bottom": .85}[pos]
            cy = {"top": .12, "middle": .5, "bottom": .8}[band]
            if abs(y - cy) < .12:
                out.append(f"text {t.id} ({t.text[:30]!r}) sits in the {band} caption band")
    return out


def checks(prompt: str, plan: EditPlan, index: FootageIndex, video: Path) -> dict:
    res: dict = {}
    want = asked_seconds(prompt)
    got = probe_duration(video)
    res["duration"] = {"ok": True if want is None else abs(got - want) <= .15 * want, "value": round(got, 2), "want": want}
    hook = [m for m in lint(plan, index) if m.startswith("hook")]
    res["hook"] = {"ok": not hook, "value": hook[:1]}
    black = black_stretches(video)
    res["black"] = {"ok": not black, "value": black[:3]}
    clash = caption_clashes(plan)
    res["captions"] = {"ok": not clash, "value": clash[:3]}
    if not plan.audio.normalize or (all(seg.muted for seg in plan.segments) and not plan.music.track):
        res["lufs"] = {"ok": True, "value": None}
    else:
        lufs = an.integrated_loudness(video, got)
        res["lufs"] = {"ok": abs(lufs - plan.audio.target_lufs) < 2.5, "value": round(lufs, 1), "want": plan.audio.target_lufs}
    if plan.music.track and plan.music.beat_sync:
        beats = (music.get(plan.music.track) or {}).get("beats", [])
        cuts = cut_times(plan)
        near = [c for c in cuts if beats and min(abs(c - b) for b in beats) <= .08]
        share = len(near) / len(cuts) if cuts else 1.0
        res["beat"] = {"ok": share >= .7, "value": round(share, 2)}
    return res


def contact_sheet(video: Path, frames: int = 8) -> bytes:
    d = probe_duration(video)
    sel = "+".join(f"eq(n\\,{int(d * 30 * (i + .5) / frames)})" for i in range(frames))
    out = video.with_suffix(".sheet.jpg")
    subprocess.run([settings.ffmpeg, "-hide_banner", "-loglevel", "error", "-y", "-i", str(video), "-vf",
                    f"select='{sel}',scale=-2:320,tile={frames}x1", "-frames:v", "1", "-vsync", "vfr", str(out)], check=True)
    return out.read_bytes()


def rubric(prompt: str, video: Path) -> tuple[dict, float]:
    import anthropic

    client = anthropic.Anthropic(api_key=live.API_KEY)
    img = base64.b64encode(contact_sheet(video)).decode()
    r = client.messages.create(model="claude-sonnet-5-5", max_tokens=300, system=RUBRIC, messages=[{"role": "user", "content": [
        {"type": "image", "source": {"type": "base64", "media_type": "image/jpeg", "data": img}},
        {"type": "text", "text": f"Brief: {prompt}"}]}])
    text = "".join(b.text for b in r.content if b.type == "text")
    scores = json.loads(text[text.find("{"):text.rfind("}") + 1])
    cost = r.usage.input_tokens * 3e-6 + r.usage.output_tokens * 15e-6
    return scores, cost


def pack_index(full: FootageIndex, sources: dict, ids: list[str]) -> tuple[FootageIndex, dict]:
    idx = FootageIndex(assets={a: full.assets[a] for a in ids})
    for i, a in enumerate(idx.assets.values()):
        a.position = i
    return idx, {a: sources[a] for a in ids}


def summarise(cases: list[dict]) -> dict:
    names = sorted({k for c in cases for k in c.get("checks", {})})
    rate = {n: round(sum(c["checks"][n]["ok"] for c in cases if n in c.get("checks", {})) /
                     max(1, sum(n in c.get("checks", {}) for c in cases)), 3) for n in names}
    scored = [c["rubric"]["avg"] for c in cases if c.get("rubric")]
    return {"cases": len(cases), "failed_to_edit": sum(1 for c in cases if c.get("error")), "pass_rate": rate,
            "all_checks_pass": round(sum(all(v["ok"] for v in c.get("checks", {}).values()) and not c.get("error")
                                         for c in cases) / max(1, len(cases)), 3),
            "rubric_avg": round(sum(scored) / len(scored), 2) if scored else None,
            "cost_usd": round(sum(c.get("cost_usd", 0) for c in cases), 4),
            "seconds_avg": round(sum(c.get("seconds", 0) for c in cases) / max(1, len(cases)), 1)}


def diff(now: dict, before: dict | None) -> None:
    print("\n=== summary" + (" (change since the last run)" if before else ""))
    b = before or {}

    def line(label, x, y, pct=False):
        f = (lambda v: f"{v * 100:.0f}%") if pct else (lambda v: f"{v}")
        delta = ""
        if isinstance(x, (int, float)) and isinstance(y, (int, float)):
            d = x - y
            delta = f"  ({'+' if d >= 0 else ''}{d * 100:.0f} pts)" if pct else f"  ({'+' if d >= 0 else ''}{round(d, 3)})"
        print(f"  {label:<18} {f(x) if x is not None else '-':>8}{delta}")

    line("cases", now["cases"], b.get("cases"))
    line("failed to edit", now["failed_to_edit"], b.get("failed_to_edit"))
    line("all checks pass", now["all_checks_pass"], b.get("all_checks_pass"), pct=True)
    for k, v in now["pass_rate"].items():
        line(f"  {k}", v, (b.get("pass_rate") or {}).get(k), pct=True)
    line("rubric avg", now["rubric_avg"], b.get("rubric_avg"))
    line("cost (USD)", now["cost_usd"], b.get("cost_usd"))
    line("seconds per edit", now["seconds_avg"], b.get("seconds_avg"))


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--packs", default="", help="comma-separated pack names (default: all)")
    ap.add_argument("--limit", type=int, default=0, help="run only the first N cases")
    ap.add_argument("--budget", type=float, default=float(live.BUDGET), help="stop after this many dollars (API mode)")
    ap.add_argument("--rubric", action="store_true", help="score contact sheets with Claude (needs SEKT_ANTHROPIC_KEY)")
    ap.add_argument("--model", default="claude-sonnet-5-5")
    a = ap.parse_args()
    if a.rubric and not live.API_KEY:
        print("--rubric needs SEKT_ANTHROPIC_KEY; running without it")
        a.rubric = False
    live.BUDGET = a.budget

    full, sources = vt.prepare()
    packs = {k: v for k, v in PACKS.items() if not a.packs or k in a.packs.split(",")}
    todo = [(p, i, q) for p in packs for i, q in enumerate(PROMPTS)]
    if a.limit:
        todo = todo[:a.limit]
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
    work = OUT / stamp
    work.mkdir(parents=True, exist_ok=True)
    print(f"{len(todo)} edits, planner: {'API' if live.API_KEY else 'local claude CLI'}, results in {work}")

    cases = []
    for pack, i, prompt in todo:
        case: dict = {"pack": pack, "prompt": prompt}
        cases.append(case)
        print(f"\n[{len(cases)}/{len(todo)}] {pack} · {prompt}", flush=True)
        idx, srcs = pack_index(full, sources, PACKS[pack])
        spent_before = live.spent
        try:
            res, plan, _log, secs, _h = live.run(idx, srcs, EditPlan(), prompt, model=a.model)
        except SystemExit as e:  # the budget
            print(e)
            case["error"] = "budget"
            break
        except Exception as e:  # noqa: BLE001 - a failed edit is a result
            case["error"] = f"{type(e).__name__}: {str(e)[:200]}"
            print("  edit failed:", case["error"])
            continue
        case.update(seconds=secs, cost_usd=round(live.spent - spent_before, 4), ops=[o.get("op") for o in res.ops],
                    question=bool(res.question), reply=(res.reply or "")[:300])
        if not plan.segments:
            case["error"] = "no edit (asked a question)" if res.question else "empty edit"
            print("  ", case["error"])
            continue
        video = work / f"{pack}-{i}.mp4"
        try:
            vt.pipeline.render_local(plan, idx, srcs, video, short_side=vt.SHORT,
                                     music_path=music.path_for(plan.music.track) if plan.music.track else None)
        except Exception as e:  # noqa: BLE001
            case["error"] = f"render failed: {str(e)[:200]}"
            print("  ", case["error"])
            continue
        case["checks"] = checks(prompt, plan, idx, video)
        print("   " + "  ".join(f"{k}:{'ok' if v['ok'] else 'FAIL'}" for k, v in case["checks"].items()),
              f"· {secs}s · ${case['cost_usd']}", flush=True)
        if a.rubric:
            try:
                scores, cost = rubric(prompt, video)
                avg = sum(scores[k] for k in ("hook", "pacing", "story", "polish")) / 4
                case["rubric"] = {**scores, "avg": avg}
                case["checks"]["rubric"] = {"ok": avg >= 3.5, "value": avg}
                case["cost_usd"] = round(case["cost_usd"] + cost, 4)
                live.spent += cost
                print(f"   rubric {avg:.2f}: {scores.get('note', '')}")
            except Exception as e:  # noqa: BLE001
                print("   rubric failed:", e)

    summary = summarise(cases)
    previous = sorted(p for p in OUT.glob("*.json"))
    before = json.loads(previous[-1].read_text())["summary"] if previous else None
    (OUT / f"{stamp}.json").write_text(json.dumps({"at": stamp, "model": a.model, "planner": "api" if live.API_KEY else "cli",
                                                   "summary": summary, "cases": cases}, indent=1))
    diff(summary, before)
    print(f"\nsaved {OUT / f'{stamp}.json'}")
    return 0


if __name__ == "__main__":
    t = time.time()
    code = main()
    print(f"took {time.time() - t:.0f}s")
    sys.exit(code)
