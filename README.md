# SEKT

[![Tests](https://github.com/pieterbesterza/sekt/actions/workflows/tests.yml/badge.svg)](https://github.com/pieterbesterza/sekt/actions/workflows/tests.yml)
![Python](https://img.shields.io/badge/python-3.12-3776AB?logo=python&logoColor=white)
![FastAPI](https://img.shields.io/badge/FastAPI-009688?logo=fastapi&logoColor=white)
![React](https://img.shields.io/badge/React-20232A?logo=react&logoColor=61DAFB)
![Google Cloud](https://img.shields.io/badge/Google%20Cloud-4285F4?logo=googlecloud&logoColor=white)

Video editor you control by describing the edit. Upload clips, say what you want in plain words, and keep refining it by chatting.

> SEKT ran as a public beta in late 2026 and has since been shut down. The code is here as a project archive.

![Landing page](samples/screens/0_landing.png)

## How it works

Every prompt turns into an **edit plan**: a JSON document listing which clips and time ranges to use, plus captions, titles, music, colour, framing and audio. The language model can only return operations from a fixed, validated set, and ffmpeg renders the plan. That design gives you:

- **Versions and undo:** every prompt makes a new version you can go back to
- **Explanations:** each change comes with a "What I changed" summary
- **Safety:** nothing outside the allowed operations can reach the renderer

![Editor](samples/screens/4_editor_1.png)

## Features

- Montages from many clips: picks the best shots, drops dark or shaky ones, cuts on the beat of the music
- Talking-head edits: removes filler words and pauses, reframes vertically around the speaker's face, word-by-word captions
- Shot analysis on upload: transcripts (Whisper), shot detection, face tracking, visual search
- Exports sized for TikTok, Reels, Shorts and YouTube, loudness-normalised
- Accounts, email verification, credits, subscription plans and payments
- Data export, account deletion, takedown and report forms, admin queue

## Architecture

```
browser (React, Firebase Hosting) ──► sekt-api (Cloud Run) ──► Firestore · Cloud Storage
     │  uploads and downloads via signed URLs                 │
     └──────────────────────► Cloud Storage                    └─► Cloud Tasks ─► sekt-worker (Cloud Run, private)
                                                                  analysis · previews · exports
```

- **Back end:** Python, FastAPI, ffmpeg, OpenCV, faster-whisper, ONNX Runtime, Anthropic API
- **Front end:** React, TypeScript, Vite, Capacitor for the mobile build
- **Infrastructure:** Google Cloud Run, Cloud Tasks, Firestore, Cloud Storage, Firebase Auth and Hosting, Docker
- **Cost controls:** services scale to zero, per-user daily footage and storage limits, uploads auto-deleted after 7 days

More detail in [ARCHITECTURE.md](ARCHITECTURE.md).

## Run locally

```bash
./run                    # http://127.0.0.1:5077
SEKT_AUTH=test ./run     # test sign-in, used by the end-to-end scripts
```

Locally, data lives in `data/` (SQLite and files) and jobs run in-process. Set `SEKT_ANTHROPIC_KEY` to enable AI edits.

## Tests

```bash
cd backend && ../.venv/bin/python -m pytest -q
```

About 640 tests covering plan operations and validation, the ffmpeg command builder, captions, the planner (with a fake client), access control, credits and plan limits, uploads, encryption and account deletion.

CI runs the full backend suite and a frontend typecheck and build on every push and pull request. The demo music library is generated with `scripts/make_demo_music.py`, so no audio files are committed.

End-to-end runs use public-domain footage (sources in [samples/SOURCES.md](samples/SOURCES.md)):

```bash
.venv/bin/python scripts/e2e.py assemble   # 11 clips -> 45 s vertical montage -> 30 s -> captions -> undo -> TikTok export
.venv/bin/python scripts/e2e.py talk       # 6.6 min interview -> cut fillers -> keep one topic -> title -> Shorts export
```
