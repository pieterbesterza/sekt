# SEKT: AI video editor (beta)

Raw footage in, finished video out. Upload clips, describe the edit in plain words, refine it by chatting.
Live at **sektvideo.com** (Google Cloud project `sekt-ai`). SEKT is a brand of Techlinx Business Solutions (Pty) Ltd.

## How it works
Every prompt produces a new **edit plan** (JSON): which clips and time ranges, captions, titles, music, colour,
framing and audio. The AI (Claude on SEKT's Anthropic key, paid for with credits) can only return operations from a fixed,
validated set. ffmpeg renders the plan. That gives versions, undo, explanations ("What I changed") and safety.

```
browser (React, Firebase Hosting) ──► sekt-api (Cloud Run, public) ──► Firestore · Cloud Storage
     │  direct upload/download via signed URLs                    │
     └──────────────────────► Cloud Storage                       └─► Cloud Tasks ─► sekt-worker (Cloud Run, private)
                                                                     analysis (whisper, shots, faces) · previews · exports
```

## Run locally
```bash
./run                    # http://127.0.0.1:5077, real Firebase sign-in (same accounts as the live site)
SEKT_AUTH=test ./run     # test sign-in for scripts/e2e.py and scripts/screenshots.py (never used in production)
```
Locally, data lives in `data/` (SQLite + files) and jobs run in-process. Secrets are generated into `.private/`
(git-ignored). Locally, AI edits use `SEKT_ANTHROPIC_KEY` if set, otherwise the developer's `claude` CLI.

Tests: `cd backend && ../.venv/bin/python -m pytest -q` (81 tests: plan operations, validation, the ffmpeg command
builder, captions, the Claude planner (with a fake client), access control, consent gate, email codes, plans, uploads,
encryption, legal forms, account deletion).

End-to-end runs on real CC0/public-domain footage (`samples/SOURCES.md`):
```bash
SEKT_AUTH=test ./run &          # then:
.venv/bin/python scripts/e2e.py assemble     # 11 clips -> 45 s vertical montage -> 30 s -> captions -> warmer -> undo -> TikTok
.venv/bin/python scripts/e2e.py talk         # 6.6 min interview -> cut ums/pauses -> keep a topic -> title -> Shorts
.venv/bin/python scripts/contact_sheet.py samples/runs/assemble
```

## Deploy
```bash
deploy/deploy.sh             # build image (Cloud Build) + deploy worker, API, website and rules
deploy/deploy.sh --no-build  # website/config only
```
**Versions and rollback:** every deploy is a new Cloud Run revision and a new Hosting release.
```bash
gcloud run revisions list --service sekt-api --region us-central1
gcloud run services update-traffic sekt-api --region us-central1 --to-revisions=REVISION=100
npx firebase-tools hosting:rollback     # or Firebase console → Hosting → release history
```

## Email verification
New email accounts must enter a 6-digit code before they can continue (`backend/app/api/verify.py`). Codes go out over
SMTP (Resend's free tier by default; Google Cloud has no mail service). Until the secret `sekt-smtp-password` exists,
the site falls back to Firebase's verification link. Locally, codes are printed in the server log.

## Pricing
Free beta plus Creator ($15/month) and Pro ($29/month), listed on `/pricing` with "Coming soon" buttons. Maths and the
launch checklist are in `PRICING.md`; limits in `backend/app/plans.py`; buying switches on with `SEKT_BILLING=1`.

## Free-tier guard rails (beta)
Cloud Run: scales to zero, at most 2 instances each. 15 min of raw footage per user per day, 1 GB of storage per user,
original uploads auto-deleted after 7 days (bucket lifecycle rule), Firestore polling throttled. Budget alert at $5.

## What works (verified 2026-10-26)
- Montage: AI picked 23 shots from 11 clips, left out the dark/shaky one, cut on the beat, added a title. 30 s TikTok
  export, −14.0 LUFS, 6.8 Mbps, rendered in 36 s.
- Talking head: removing fillers and pauses, reframing vertically around the face, word-highlight captions, keeping a
  topic under 60 s, title card, Shorts export.
- Sign-in, email codes, consent gate, AI credits (SEKT's Anthropic key), PayFast plans and credit packs, data export, account deletion, takedown and report
  forms, admin queue.

## Rough / missing (honest list)
- Face tracking is a static crop per shot (no panning yet). "Find the shot with the dog" relies on transcripts and
  shot quality, not image understanding (no visual embeddings yet).
- Music: three synthesised demo tracks only. Users can upload their own.
- Phone sign-in, content screening (Cloud Vision / PhotoDNA), Workspace email and GPU transcription are in the
  scalable plan (they cost money).
- Legal pages are drafts that need a South African attorney's review before paid plans.
- Cold starts: the first request after idle takes a few seconds.
