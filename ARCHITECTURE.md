# SEKT: how it's built and where everything is

A map of the whole project, written so you can work on it by hand. For the visual rules see `DESIGN.md`, for who the
product is for see `PRODUCT.md`, for the pricing maths see `PRICING.md`.

---

## 1. The big picture

SEKT has three parts:

1. **The website** (React + TypeScript, in `frontend/`). This is what people see at sektvideo.com: the landing page,
   the dashboard and the editor. It runs in the visitor's browser. Firebase Hosting serves it.
2. **The API** (Python + FastAPI, in `backend/`). The website calls it for everything: sign-in checks, projects,
   chat edits, credits and billing. It runs on Google Cloud Run as the service **`sekt-api`**.
3. **The worker** (the *same* Python code, started in a different mode). It does the heavy jobs: analysing uploaded
   clips, rendering previews and rendering exports with ffmpeg. It runs on Cloud Run as **`sekt-worker`**, which
   is private and only Cloud Tasks can call it.

```
 browser (React app from Firebase Hosting)
    │  every call carries the user's Firebase sign-in token
    ▼
 sekt-api (Cloud Run, public) ──► Firestore (all records: users, projects, versions, credits …)
    │                          ──► Cloud Storage (video files)  ◄── browser uploads/downloads directly via signed links
    │                          ──► Anthropic API (Claude: turns a request into edit operations)
    │  queues a job
    ▼
 Cloud Tasks (queue "sekt-jobs") ──► sekt-worker (Cloud Run, private): analyse · preview · export (ffmpeg, whisper)
```

**The key idea:** a video is never edited directly. Every edit produces a new **edit plan**, a JSON document that
describes the whole output video: which clips and which seconds, captions, titles, music, colour and framing. The AI
can only return operations from a fixed list (`backend/app/plan/ops.py`). Those operations change the plan, and ffmpeg
renders the plan. That is where versions, undo and the "What I changed" notes come from.

---

## 2. Where it runs (Google Cloud project `sekt-ai`, region `us-central1`)

| Thing | Google Cloud / Firebase service | Name |
|---|---|---|
| Website files | Firebase Hosting | `sekt-ai` (domain sektvideo.com) |
| API | Cloud Run | `sekt-api` (1 CPU, 2 GB, scales to 0, max 2 instances) |
| Worker | Cloud Run | `sekt-worker` (4 CPU, 8 GB, one job at a time, private) |
| Job queue | Cloud Tasks | `sekt-jobs` |
| Lifecycle email sweep | Cloud Scheduler (free: 3 jobs) | `sekt-lifecycle` (every 3 h → `POST /internal/lifecycle` on the API, OIDC) |
| Database | Firestore | collections listed in section 6 |
| Video files | Cloud Storage | bucket `sekt-ai.firebasestorage.app`, mounted into both services at `/mnt/media` |
| Sign-in | Firebase Authentication (Identity Platform) | email + password, Google |
| Secrets | Secret Manager | `sekt-app-secret`, `sekt-anthropic-key`, `sekt-anthropic-paid-key`, `sekt-smtp-password`, `dodo-api-key`/`dodo-webhook-secret` (live) and `dodo-test-*` (staging) |
| Docker image | Artifact Registry | `us-central1-docker.pkg.dev/sekt-ai/sekt/app` |
| Service account | IAM | `sekt-run@sekt-ai.iam.gserviceaccount.com` |

Outside Google:
- **Anthropic** (Claude) for AI edits. Paid with SEKT's key, and users spend credits.
- **Resend** sends email (verification codes, notifications) over SMTP.
- **Dodo Payments** (merchant of record) sells subscriptions and credit packs and handles sales tax and VAT.

Useful consoles:
- Users and data: Firebase console → Firestore → `users`. Or the site's own admin page at `sektvideo.com/admin`.
- Logs: Google Cloud console → Cloud Run → `sekt-api` or `sekt-worker` → Logs.
- Deploy history and rollback: Cloud Run → service → Revisions, and Firebase console → Hosting → release history.

---

## 3. Folder map

```
backend/            Python API + worker (one codebase)
  app/              the application (details in section 4)
  tests/            pytest tests (run these after any backend change)
  requirements.txt  Python packages
frontend/           React website (details in section 5)
  src/              the code
  public/           static files copied as-is: icons, sitemap.xml, robots.txt, landing-page videos/images
  index.html        the one HTML page (meta tags, fonts, structured data for Google)
  vite.config.ts    build tool settings
deploy/             deploy.sh, Firestore/Storage security rules, bucket CORS
scripts/            helper scripts: end-to-end tests, screenshots, demo music, walkthrough videos
assets/music/       bundled royalty-free demo music + manifest.json
assets/fonts/       Montserrat (OFL) for text; Material Icons (Apache-2.0) and its shifted copy SEKT Icons for icons;
                    metrics.json (glyph widths) and icons.json (icon names), both made by scripts/font_metrics.py
samples/            test footage for scripts/e2e.py (sources in samples/SOURCES.md)
data/               LOCAL ONLY: database + files when you run on your own machine (git-ignored)
.private/           LOCAL ONLY: generated local secrets (git-ignored)
Dockerfile          the image for sekt-api and sekt-worker (Python 3.12 + static ffmpeg + whisper model)
run                 start everything on your machine
firebase.json       Hosting config (deploy.sh rewrites it each deploy, with the security headers)
*.md                README, DESIGN, PRODUCT, PRICING, TODO, RESEARCH, this file
```

---

## 4. The backend, file by file (`backend/app/`)

### Start-up and settings
| File | What it does |
|---|---|
| `main.py` | Creates the FastAPI app and plugs in every router. `SEKT_ROLE` picks the mode: `api` (public API), `worker` (job runner) or `all` (local: both, plus it serves the built website). Also `/api/health`. |
| `config.py` | **Every setting in one place.** Each value comes from an environment variable with a local default: limits (upload size, minutes a day, storage), credit amounts and AI budgets, admin emails (`SEKT_ADMIN_EMAILS`), email (SMTP), Paddle, Google Cloud names. Also `TERMS_VERSION` / `PRIVACY_VERSION`. Change one and everyone must re-accept. |
| `plans.py` | The plans (Free, Creator, Pro): prices, limits and the feature lists shown on /pricing. |
| `exports.py` | Export options and their plan rules (frame rate, High quality, HEVC, 4K, length caps): `option_error` refuses what the plan doesn't include, `resolve` turns a request into the real settings (never 4K above the source, a lapsed plan falls back to Free). Checked on the server for every export. |
| `handoff.py` | Editor handoff files built from a version's plan: FCPXML 1.10 (Final Cut, Resolve), Premiere XML (xmeml v4), CMX3600 EDL and SRT captions. Pure functions; `GET /projects/{pid}/versions/{n}/handoff/{fmt}` serves them (SRT on every plan, the rest on Pro). They point at the original files by name, so the editor relinks. Grades, graphics, burned-in captions, music and voiceover don't carry over. |

### Security and accounts
| File | What it does |
|---|---|
| `security.py` | Checks the Firebase sign-in token on every request, creates the user record on first visit, and enforces the gates: verified email, accepted terms, not suspended, admin only. Also holds the rate limiter and `audit()` (the audit log). |
| `crypto.py` | HMAC signatures for short-lived media links and email codes. |
| `mailer.py` | Sends email over SMTP (Resend), and `layout()`, the one email template (DESIGN.md colours, SEKT only). Locally it just prints to the log. |
| `lifecycle.py` | Lifecycle emails: video ready (only when SEKT isn't open), finish your first video (day 1), AI edits refilled, unused AI edits, a 14-day win-back. Per-kind opt-outs (`users.email_off`), signed one-click unsubscribe (RFC 8058 headers), each email at most once (`email_log`), and a daily cap (`SEKT_LIFECYCLE_DAILY_CAP`, 70 live / 20 staging) to stay inside Resend's free 3,000 a month. `touch()` keeps `last_seen_at` / `active_day` (one write a minute). `sweep()` runs from Cloud Scheduler. |
| `samples.py` | "Try with sample footage": six CC0 clips in `samples/raw/` analysed once per environment into a template project (admin: `POST /api/admin/samples/build`), copied into a user's storage on demand (no upload, no wait, not counted in the footage allowance). The first AI edit on a sample project is free once per account (`users.sample_edit_used`). |

### Data and files
| File | What it does |
|---|---|
| `store.py` | The database layer. Firestore in the cloud, SQLite locally and in tests, both behind the same API: `db().get / put / update / query / transact_update`. The collection names are at the top. |
| `storage.py` | File storage. Locally it's `data/blobs`. In the cloud it's the bucket, mounted as a folder so ffmpeg can read and write plain paths. It also makes signed upload and download links for the browser. |
| `jobs.py` | The job system (analyse / preview / export). Locally: background threads. In the cloud: each job becomes a Cloud Task that calls the worker. Job progress lives in the `jobs` collection, and the website polls it. |
| `services.py` | **Where the heavy work happens.** The job handlers: `handle_analyze` (analyse an upload), `handle_preview` and `handle_export` (render a plan with ffmpeg), plus the loudness pass and the watermark rule. |

### The AI and the edit plan (the "brain")
| File | What it does |
|---|---|
| `ai/rules.py` | Instant edits without AI: "make it vertical", "30 seconds", "add captions", "warmer", "undo". Free and offline. Tried first. |
| `ai/planner.py` | The planner interface: request + current plan + footage description → a validated list of operations. Also the system prompt Claude receives. |
| `ai/anthropic_planner.py` | The Claude API call (on SEKT's key). It records the cost in `usage`. |
| `ai/agent.py` | **The editing agent**, used for anything `rules.py` can't do. It works in a loop: reads the project, inspects footage (`read_transcript`, `find_moments`, `look_at_footage`), edits a draft (`edit`), looks at real frames of it (`review_draft`, at most 2 per edit) and calls `finish`. Hard limits per edit: 8 turns, 18 images, 170 seconds, $0.60. Each step is written to `agent_status` on the project so the chat can show it. |
| `ai/guard.py` | Prompt-injection defences. Anything from footage (speech, on-screen text, file names) is treated as an attack: cleaned, fenced, delivered as a tool result, and the agent has no tools beyond this project's draft. The chat handler re-validates everything it returns. |
| `ai/vision.py` | At upload, one frame per shot goes to Claude Haiku, which describes it, so the AI can find "the shot with the dog". |
| `ai/outline.py` | Story first: on the first AI edit of a talking-head or promo project the agent plans a 3–6 beat sheet (hook, middle, call to action, with the lines and shots it will use) and changes nothing. The user edits the beats in the chat, then "Build it" cuts the video to them. Outline + build cost one credit together; "Skip outline" goes straight to the edit. |
| `ai/types.py` | Shared types for the planners. |
| `plan/schema.py` | **The edit plan format** (pydantic models): clips, captions, titles, music, colour, aspect ratio. |
| `plan/ops.py` | **The fixed list of edit operations** the AI may use, each validated and applied to a copy of the plan. To give the AI a new ability, add an operation here. |
| `plan/auto.py` | The maths the operations call: shot scoring, assembling a montage, removing filler words and pauses, fitting to a length, cutting on the beat. |
| `plan/styles.py` | The one-click styles (UGC, talking head, lifestyle …). Each is a recipe of ordinary operations. |
| `plan/diff.py` | Writes the "What I changed" notes by comparing two plans. |
| `plan/suggest.py` | The 3–4 suggestion chips under the chat box, picked from the edit state (`GET /projects/{pid}/suggestions`). A chip is a direct edit (free) or a chat prompt; `ai` is true when rules.py can't do it and it will cost a credit. |
| `plan/footage.py` | The footage index: everything analysis learned about a clip. |

### Media processing
| File | What it does |
|---|---|
| `media/analyze.py` | Runs once per upload: proxy video, thumbnails, shot detection, quality, faces, speech, silences, loudness, and beats for music. |
| `media/people.py` | Who is on screen: faces found with YuNet and recognised with SFace (OpenCV models, baked into the image at `/opt/models`), linked into head tracks and matched into people across clips (P1, P2 …). Feeds `spotlight` (pause on each person + a name tag that follows their head), `follow` on texts and the subject framing. |
| `media/speakers.py` | Speaker framing (Creator and Pro): for a 9:16 reframe of two-person footage, YuNet's mouth landmarks give each face's lip movement, and while there is speech the crop goes to whoever's lips move most (held at least 1.2 s; a cut when they're far apart, a short pan when close). Free gets the smoothed subject-following path. |
| `media/fetch.py` | Gets one public video from a link for a style reference: allow-listed sites, https only, yt-dlp limited to those sites' extractors, no cookies, none of our secrets in its environment, byte and time limits. Every failure becomes a readable message. |
| `media/reference.py` | Style DNA: measures how a reference video is edited (cut rhythm, opening pace, caption position and size, colour, punch-ins, flashes). Only the numbers are kept; the file is deleted straight after. |
| `media/embed.py` | Visual search: CLIP ViT-B/32 (int8 ONNX, baked into the image at `/opt/models`, CPU only) turns frames into vectors at analysis, so the agent's `find_visual` tool can search footage by what's in it ("a dog on a beach"), and find calmer, brighter or duplicate shots. Clips analysed before this are indexed on the first visual search. |
| `media/transcribe.py` | Speech to text with word timings (faster-whisper; the model is built into the Docker image). |
| `media/ffmpeg.py` | Runs ffmpeg/ffprobe safely: argument lists only (never a shell), with timeouts and cancel. Also detects HDR video (iPhones record HDR) and holds the tone-mapping filter that turns it into normal video; without it HDR clips look grey and flat. |
| `render/builder.py` | **Turns a plan into an ffmpeg command.** It's a pure function, so it's easy to test. |
| `render/captions.py` | Captions and on-screen text as an ASS subtitle file that ffmpeg burns in. Includes the text layout engine: measures text with the real font widths, wraps evenly, sizes, keeps texts inside the safe area, stacks them so nothing overlaps, and moves captions out of the way. Text styles (bold, box, highlight, outline, minimal, statement, and the drawn shapes button, panel, sticker, list) and animations (pop, bounce, pulse, slide up, typewriter, fade) are drawn here. |
| `render/live.py` | The instant preview's recipe (`GET /projects/{pid}/versions/{n}/live`): segments with crop centres, crossfades, texts and captions placed by the same layout code as the render, plus `skipped` (what the browser can't draw). `frontend/src/editor/Live.tsx` plays it on a canvas, and also draws the viewer handles and the reframe box from it. |
| `render/motion.py` | Graphics (`plan/elements.py`) drawn frame by frame with Skia into a transparent qtrle video, which ffmpeg overlays with `alpha=premultiplied`. Pixels must stay premultiplied or glows turn into solid bands. Sized from the frame's short side so previews and exports match. |
| `render/pipeline.py` | One render without the job system: everything between a plan and the ffmpeg command. `services.render` adds progress and storage; `scripts/verify_tools.py` calls the same code. |
| `render/chunks.py` | Chunked exports: a long export is split at cuts into parts of about a minute (never inside a crossfade), each part is rendered on its own and cached by a hash of everything that affects its pixels, then the parts are joined and the audio mixed once. A re-export after a small edit only re-renders the parts that changed. |
| `render/stills.py` | A single frame of the draft without rendering the video. This is what `review_draft` shows the agent. |
| `render/icons.py` | Icons in on-screen text: `:name:` in a text is a Material Icons glyph; emoji are turned into matching icons. |
| `music.py` | The bundled music library plus music the user uploads. |
| `taste.py` | Taste memory: counts the user's corrections and undos per kind of change; after the same one twice the chat offers "Remember this?". Saved preferences live in the user's settings (Free keeps 3, Creator and Pro unlimited, limit in `plans.py`) and reach the agent fenced, as preferences, never as instructions. |

### Money
| File | What it does |
|---|---|
| `credits.py` | AI credits: balances (plan / topup / free buckets), the 5 sign-up credits with anti-abuse checks, spending, the ledger (`credits` collection) and daily AI budgets per pool. Top-up pack prices are here. |
| `dodo.py` | Dodo Payments API: catalog lookup by product `metadata.sekt`, hosted checkout sessions, plan switches, cancel, refunds, portal links, webhook signatures (Standard Webhooks). |
| `dodo_catalog.py` | Creates SEKT's products in Dodo (`python -m app.dodo_catalog`, safe to rerun). |

### API endpoints (`api/`): what the website calls
| File | URL prefix | What it covers |
|---|---|---|
| `account.py` | `/api/me`, `/api/consent`, `/api/account…` | Who am I, accept terms, settings, data export, delete account |
| `verify.py` | `/api/verify…` | The 6-digit email code |
| `projects.py` | `/api/projects…` | Dashboard, create/rename/delete projects, uploads |
| `editor.py` | `/api/projects/{id}/chat`, versions, export, jobs | **The chat edit flow** (section 7), versions, styles, exports |
| `studio.py` | various | Timeline and transcript edits, brand kit, share links, storage clean-up |
| `media.py` | `/api/media…` | Signed links to files; local uploads |
| `billing.py` | `/api/billing…` | Plans, Dodo checkout, webhooks, plan switches, cancel, customer portal |
| `referrals.py` | `/api/referrals…` | Invite links and cash referrals: the friend gets 5 free AI edits; the inviter earns $5 when the friend first pays for a plan (held 30 days, voided by refunds), and requests a payout from $20. `on_paid` is called from `billing.py` and `play.py`; payouts are paid by hand from the admin page (`/api/admin/payouts…`). |
| `creators.py` | `/api/creators…`, `/api/admin/creators…` | Creator program: apply, send the video link, admin approve/complete/reject. The tiers are at the top. |
| `support.py` | `/api/support` | The in-app support form |
| `legal.py` | `/api/legal…` | Public takedown and abuse report forms |
| `admin.py` | `/api/admin…` | Admin page data: support, creators, takedowns, reports, users, audit, suspend |
| `internal.py` | `/internal/run/{job}` | Worker only: Cloud Tasks calls this to run a job |
| `common.py` | n/a | Shared helpers: ownership checks (a user only ever sees their own things), serializers |

### Data files
- `data/disposable_domains.txt`: throwaway email domains that get no free credits.
- `data/made-with-sekt.png`: the "Made with SEKT" watermark on free-plan exports.

---

### Growth and distribution (prompt 05)
| File | What it does |
|---|---|
| `api/publish.py` | Connect YouTube / Instagram / TikTok accounts (OAuth, state signed for 15 min, tokens encrypted with `crypto.py`), post an export now or scheduled (`publish` job with `not_before`), cancel, AI-written copy for paid plans (no credit). Hidden until the platform's `sekt-*` secrets exist. |
| `publishing.py` | The worker side: refreshes the token and uploads through each platform's official API (YouTube resumable upload, Instagram Reels container, TikTok Direct Post). |
| `api/tools.py` | The free `/tools/*` pages: one rule-engine edit, no account, 60 s at 720p with the mark, 3 a day per IP and `SEKT_TOOL_RUNS_PER_DAY` (12) in total. |
| `api/showcase.py` | "Feature my video" opt-in with consent version; admin queue; "Used" pays 50 credits once and emails a thank-you; withdrawing deletes the offer. |
| `growth.py` | Share-page remix: copies a shared video's measured style (never its footage) into a new project and credits the sharer. |

## 5. The frontend, file by file (`frontend/src/`)

### The app shell
| File | What it does |
|---|---|
| `main.tsx` | Entry point. Starts React and the router, and captures `?ref=` invite codes. |
| `App.tsx` | **All the routes (URLs → pages)**, the signed-in check and gates (verify email → accept terms → app), the sidebar (`Shell`), the public layout (`Public`), toasts and the cookie notice. To add a page, add a `<Route>` here. |
| `api.ts` | `api("/api/…")` helper used everywhere. It adds the sign-in token and turns errors into messages. Also handles uploads. |
| `firebase.ts` | Sign-in (email, Google, password reset) with Firebase Auth. |
| `config.ts` | Public settings: Firebase web config, brand name and support email, community links (YouTube, Instagram, Reddit). |
| `styles.css` | **All app styles.** The colour and size tokens are at the top (see DESIGN.md). |
| `consent.ts` | Cookie consent + Google Ads conversion tracking. |
| `billing.ts`, `limits.ts`, `referral.ts`, `title.ts` | Dodo hosted checkout redirect, plan-limit upsell events, invite-link handling, browser tab titles. |

### Pages (`pages/`)
| File | URL |
|---|---|
| `Landing.tsx` | `/` when signed out: the landing page (its parts are reused by UseCase and Creators) |
| `UseCase.tsx` | `/for/real-estate`, `/for/fitness` … (text in `landing/useCases.ts`) |
| `Creators.tsx` | `/creators`: creator program page and application form |
| `Auth.tsx` | `/login`, `/signup`, `/reset` |
| `Onboarding.tsx` | `/verify` (email code) and `/welcome` (accept terms) |
| `Dashboard.tsx` | `/` when signed in, `/exports` |
| `Editor.tsx` | `/p/<project id>`: the editor (its parts are in `editor/`) |
| `Settings.tsx` | `/settings`: profile, AI model, brand kit, invite link, delete account |
| `Referrals.tsx` | `/referrals`: refer and earn: invite link, earnings, friends, payout request |
| `Pricing.tsx`, `BillingSection.tsx` | `/pricing` and plan/billing management |
| `wallet/Wallet.tsx` | `/wallet` and the credits chip in the top bar |
| `Support.tsx` | `/support` |
| `Admin.tsx` | `/admin` (admins only) |
| `Legal.tsx` | `/legal/*`, `/report`, `/legal/takedown` (text in `legal/content.ts`) |
| `Watch.tsx` | `/w/<token>`: public share link |
| `Status.tsx`, `NotFound.tsx` | `/status`, 404 |

### The editor (`editor/`)
`Chat.tsx` (the assistant panel), `Player.tsx` (the viewer), `Timeline.tsx` (tracks you can drag), `Transcript.tsx`
(edit by text), `Bin.tsx` (footage and music), `Styles.tsx` (style cards), `ExportModal.tsx`, `RightsModal.tsx`
(upload rights confirmation), `ActivityBar.tsx` (upload/render status), `Tutorial.tsx` (the first-video guide: it
watches real project state and moves on by itself; progress is saved through `tutorial.ts`), `types.ts`.

### The landing page (`landing/`)
`Hero.tsx` + `cuttingRoom.ts` (the 3D hero: phone photo with real edits playing on it), `backdrop.ts` (the moving
dark background), `plan.ts` (the "type a prompt" demo), `useCases.ts` (text for the /for pages), `landing.css`
(all landing styles, under `.lp`).

### Shared components (`components/`)
`Icon.tsx` (all icons as inline SVG; add new ones here), `Logo.tsx`, `Modal.tsx`, `Confirm.tsx`,
`StorageModal.tsx`, `Upsell.tsx`.

---

## 6. The database (Firestore collections)

All defined at the top of `backend/app/store.py`. Browsers can't read Firestore directly (`deploy/firestore.rules`
denies everything). All access goes through the API.

| Collection | One document per | Notes |
|---|---|---|
| `showcase` | export offered to the showcase | consent version, status pending/used/not_used |
| `tool_runs`, `tool_days` | free tool run / day count | anonymous, files under `tools/` swept by `lifecycle.py` |
| `publish_accounts`, `publish_posts` | connected account / one post | tokens encrypted; posts are scheduled → queued → uploading → done/failed |
| `users` | account | email, name, plan, `credits` buckets, `is_admin`, `suspended`, strikes, consent, settings |
| `projects` | project | owner `uid`, name, active version |
| `assets` | uploaded file | status, file keys, duration |
| `versions` | edit plan version | the full plan JSON, prompt, "What I changed" |
| `messages` | chat message | the editor conversation |
| `jobs` | analyse/preview/export job | status and progress (the website polls it) |
| `exports` | finished export | file key, preset |
| `credits` | credit change | the ledger: every +/- with the reason |
| `usage` | AI call | model, tokens, cost in USD, pool (feeds the daily budgets) |
| `signup_grants` | real inbox | stops the same inbox getting free credits twice |
| `subscriptions`, `payments`, `orders` | Dodo records | subscriptions, payments (keyed by Dodo payment id), credit pack orders |
| `referrals` | invite code | code → inviting user |
| `referral_earnings` | referred friend's first paid plan | id is the friend's user id; status pending → available → paid, or void |
| `payouts` | payout request | amount, PayPal/Wise email, legal name, country; paid by hand |
| `creators` | creator program application | id is the applicant's user id |
| `shares` | share link | public token → project/export |
| `support`, `takedowns`, `reports` | form submission | shown on the admin page |
| `audit` | security-relevant action | who did what, from which IP |
| `email_codes` | pending email code | |
| `email_log` | lifecycle email sent | id `uid:kind:key`; makes each email once-only and counts the daily cap |

Files in the bucket live under `users/<uid>/…` (uploads, proxies, thumbnails, previews, exports). Original uploads
are deleted after 7 days by a bucket lifecycle rule.

---

## 7. How things flow

### An upload
1. The browser asks the API for a signed upload link (`api/projects.py`) and uploads straight to Cloud Storage.
2. The API queues an **analyse** job → Cloud Tasks → worker → `services.handle_analyze` → `media/analyze.py`
   (shots, speech, faces, beats) → `ai/vision.py` describes each shot. The result is saved as the footage index.

### A chat edit ("make it 30 seconds with upbeat music")
1. `Chat.tsx` posts to `/api/projects/<id>/chat` (`api/editor.py → chat`).
2. `ai/rules.py` tries it as an instant edit first (free). If that fails, `credits.funding()` checks the user can pay,
   then `ai/agent.py` runs the agent loop on a working draft. Each step lands in `agent_status`; `Chat.tsx` polls
   `/api/projects/<id>/status` every 1.5 seconds and shows it ("Planning the edit", "Checking the result").
3. The agent hands back operations. `plan/ops.py` validates and applies them to a copy of the plan → a new version is
   saved in `versions`, and `plan/diff.py` writes "What I changed". Credits are spent only if the video changed.
4. A **preview** job is queued → worker → `services.handle_preview` → `render/builder.py` builds the ffmpeg command
   → a low-res preview appears in `Player.tsx`.

### A reference video ("copy this video's style")
From a link: `POST /api/projects/{pid}/reference-link` checks the rights box and the site (`fetch.clean_link`) and queues
a `reference` job with no asset. The worker downloads to a temp folder (720p at most), then runs the same study, and the
temp folder takes the video with it. A failed reference of either kind posts its reason in the chat, because it has no
clip in the media panel to show it on. yt-dlp and deno are pinned in `requirements.txt`; sites change, so a link that
stops working usually needs a newer yt-dlp and a redeploy. Upload is always the fallback. Checked from Cloud Run on
2026-11-05: Instagram, Facebook and X download; YouTube ("confirm you're not a bot") and TikTok refuse our servers, so
the menu lists only the first three and those two get a plain "blocking downloads" reply. We don't work around the blocks.

From a file:
`RightsModal.tsx` confirms the rights, then the upload goes through the normal route as a `reference` asset. The
`reference` job runs on the `analyze` lane (every job kind needs an entry in `jobs.LANES`, or enqueue fails with a 500):
`media/reference.py` measures the style, `vision.style_notes` describes it, the result is saved as `reference` on the
project and the file is deleted. Later edits read those numbers; nothing of the video reaches the output.

Choosing what to copy: `trends._style_parts` is the one list of what a measured style can do, each part with its ops.
`style_view` turns it, plus the graphics `style_notes` saw (`elements`), into the popup (`editor/StylePicker.tsx`), which
opens by itself once per study. `POST /api/projects/{pid}/reference/picks` saves `reference.picked`; from then on
`dna_ops` runs only the picked parts and `picked_reference` hides unpicked graphics and the notes from the AI, so the
limit doesn't rest on the prompt. Graphics have no ops: the AI builds its own version of each. The message sent after
saving is fixed text, so nothing read off someone else's video ever arrives as words from the user. `seen_captions`
lets the frame look overrule the text detector, which fires on sparkle and busy backgrounds.

### Following a subject (`track_subject`)
`media/analyze.py` samples the clip at `TRACK_FPS` (4 a second), then `camera_path` smooths the hits into at most
`TRACK_POINTS` (48) crop points. The smoothing is deliberately light (sigma .15): heavier smoothing lags behind a
speaker who moves and clips their head at the frame edge.

### Caption placement
`render/captions.py` keeps captions off faces, on-screen text and graphics: `_face_band` finds where faces sit and
`_free_y` picks a height that clears them. Each caption line is placed once for its whole time on screen, because its
words are separate events and placing them one by one made lines jump. Captions are always one line and libass never
re-wraps them (`WrapStyle: 2`), so `chunk_words` breaks lines by measured width, and the longest word in the video sets
the font size if it wouldn't otherwise fit. Words that arrive one at a time (`subtle`, `pop`) are drawn with the rest of
the line invisible, so a centred line doesn't slide sideways.

### An export
Same as a preview, but at full quality with a loudness pass, at the chosen shape and options (`handle_export`).
Free-plan exports get the "Made with SEKT" mark. Options (frame rate, High quality, HEVC, 4K) and the length cap
(Free 15 min, Creator 30, Pro 60) are checked in `exports.py` when the export is queued.

Exports longer than a few minutes render in parts (`render/chunks.py`): the export job queues `export_part` helper
tasks, and every task claims parts from the same list until none are left, so up to two workers render one export at
once. Finished parts are cached in the bucket under the project, keyed by content, and old ones are removed. A task
stops claiming parts before Cloud Tasks' 30-minute limit and requeues itself. Free exports run in their own queue
(`sekt-jobs-free`, one at a time); paid ones use `sekt-jobs`, and a long free export pauses between parts while a paid
one is waiting.

Big uploads (over 200 MB) are first turned into a 1080p H.264 copy in the browser (`frontend/src/fastUpload.ts`,
WebCodecs through mediabunny), except HDR clips, which the server tone-maps. Pro can keep untouched 4K originals
for 4K exports (Settings → Uploads).

### A payment
`/api/billing/checkout` (or `/topup`) creates a Dodo checkout session for the right product, with `metadata` saying
who it's for. `billing.ts` sends the browser to Dodo's hosted checkout, which returns to `/wallet?billing=...`. Dodo
then calls `/api/billing/dodo/webhook` (Standard Webhooks signature, checked in `dodo.py`): `payment.succeeded`
records the payment, sets the plan or adds top-up credits; `subscription.*` keeps the plan in step (renewals, on
hold, cancellations, plan changes); `refund.succeeded` and `dispute.*` handle refunds and chargebacks. Switching
plans calls Dodo's change-plan on the existing subscription (prorated straight away).

---

## 8. Working on it yourself

### One-time setup (Linux)
```bash
sudo apt install -y ffmpeg python3-venv nodejs npm
./run          # first run creates .venv, installs Python packages, builds the website
```

### Run it locally
```bash
./run                    # http://127.0.0.1:5077 with real sign-in (same accounts as the live site)
SEKT_AUTH=test ./run     # fake sign-in for scripts/tests: set localStorage "sekt_dev_token" = "test:<id>:<email>"
```
Locally, everything runs in one process: SQLite in `data/`, files in `data/blobs`, jobs in threads. AI edits use
`SEKT_ANTHROPIC_KEY` if you set it, otherwise your own `claude` command-line tool.

`./run` rebuilds the website only when a frontend file changed. For fast frontend work with live reload:
```bash
./run                               # terminal 1: the API on :5077
cd frontend && npm run dev          # terminal 2: http://127.0.0.1:5078, live reload (proxies /api to :5077)
```

### Check your changes
```bash
cd backend && ../.venv/bin/python -m pytest -q     # backend tests (about 20 s)
cd frontend && npm run typecheck                   # TypeScript errors
cd frontend && npm run build                       # what deploy runs
```

### Deploy to production
```bash
deploy/deploy.sh             # everything: builds the Docker image (~10 min), deploys worker, API, website, rules
deploy/deploy.sh --no-build  # website / config only (fast; reuses the last image)
```
You need `gcloud` signed in to the `sekt-ai` project (`gcloud auth login` and `gcloud auth application-default login`).
The script ends with a health check and prints "✔ Deployed".

**Roll back:**
```bash
gcloud run revisions list --service sekt-api --region us-central1
gcloud run services update-traffic sekt-api --region us-central1 --to-revisions=REVISION=100
npx firebase-tools hosting:rollback
```

### Change a setting in production
Settings come from environment variables (see `config.py`). Production values are set in `deploy/deploy.sh`
(`--set-env-vars`). Secrets are set in Secret Manager. To change a secret:
`echo -n "value" | gcloud secrets versions add sekt-smtp-password --data-file=- --project sekt-ai`, then redeploy.

---

## 9. "Where do I change…?"

| I want to change… | Go to |
|---|---|
| Landing page text | `frontend/src/pages/Landing.tsx` (STEPS, BENEFITS, FAQ at the top) |
| A /for/ page, or add one | `frontend/src/landing/useCases.ts` (and `frontend/public/sitemap.xml`) |
| Plan prices, limits, feature lists | `backend/app/plans.py` (+ the price sentence in `Landing.tsx`, `PRICING.md`) |
| Credit pack prices | `PACKS` in `backend/app/credits.py` |
| Free sign-up credits, daily AI budgets | `config.py` defaults / `deploy/deploy.sh` env vars |
| Creator program rewards | `TIERS` in `backend/app/api/creators.py` (and `FALLBACK` in `pages/Creators.tsx`) |
| Referral rewards | `REWARD` (friend's AI edits), `CASH_REWARD_USD`, `HOLD_DAYS`, `MIN_PAYOUT_USD`, `REFERRER_MONTHLY_CAP` in `backend/app/api/referrals.py` |
| Who is an admin | `SEKT_ADMIN_EMAILS` in `config.py` |
| What the AI is told | `SYSTEM` (the system prompt) in `backend/app/ai/planner.py` |
| A new kind of edit | add an operation in `backend/app/plan/ops.py` (+ test in `backend/tests/test_plan_ops.py`) |
| A one-click style | `backend/app/plan/styles.py` |
| Caption look, on-screen text styles and animations | `backend/app/render/captions.py` (text fields in `plan/schema.py` `TextItem`, the AI's text tools in `plan/ops.py`: `add_text`, `update_text`, `text_style`) |
| A new font | put the .ttf in `assets/fonts/`, run `scripts/font_metrics.py`, use it in `render/captions.py` |
| Export shapes/quality | `backend/app/render/builder.py`, `backend/app/exports.py`, `frontend/src/editor/ExportModal.tsx` |
| Editor handoff files | `backend/app/handoff.py` |
| Colours, fonts, spacing | tokens at the top of `frontend/src/styles.css`; landing in `frontend/src/landing/landing.css` |
| Legal pages | `frontend/src/legal/content.ts` (bump `TERMS_VERSION`/`PRIVACY_VERSION` in `config.py` to make users re-accept) |
| Emails sent | text is inline where they're sent (`api/verify.py`, `api/support.py`, `api/creators.py`), sending in `mailer.py` |
| Site icon, social preview image | `frontend/public/` + `frontend/index.html` |
| Security headers / CSP | the `CSP=` line in `deploy/deploy.sh` (not `firebase.json`, which is regenerated) |
| Community links (YouTube, Instagram, Reddit) | `frontend/src/config.ts` |

---

## 10. Scripts (`scripts/`)

| Script | Use |
|---|---|
| `e2e.py` | Full edit runs through the real API on sample footage (`assemble` or `talk`). Needs `SEKT_AUTH=test ./run`. |
| `contact_sheet.py` | Frame grids of rendered videos, to eyeball results |
| `screenshots.py` | Screenshots of the local app pages |
| `agent_live.py` | The real agent on real footage: `demo` (rendered edits), `redteam` (injection attacks), `frames` (injection burned into the picture). With `SEKT_ANTHROPIC_KEY` set it uses the API, stops at `AGENT_BUDGET` dollars and prints the cost per edit |
| `trend_scan.py` | Style numbers for videos you may download, to compare with the recipes in `plan/trends.py` |
| `eval_edits.py` | Edit-quality evals: footage packs × prompts through the real agent, rendered and measured (length, hook, black frames, caption clashes, loudness, cuts on beat, optional Claude rubric with `--rubric`). Saves `samples/runs/eval/<time>.json` with cost per edit and prints the change since the last run. Free on the local `claude` CLI; on the API it stops at `--budget` |
| `verify_tools.py` | Renders every edit operation through the real pipeline and measures that the video really changed |
| `cloud_selftest.py` | Checks the production pipeline (Firestore → Storage → Tasks → worker) |
| `make_demo_music.py` | Generates the three bundled demo tracks |
| `font_metrics.py` | Rebuilds `assets/fonts/metrics.json`, `icons.json` and `SEKTIcons-Regular.ttf` after adding or changing a font (needs `pip install fonttools`) |
| `walkthrough_*.py` | Record and cut the YouTube walkthrough videos |
