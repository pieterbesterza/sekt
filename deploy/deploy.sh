#!/usr/bin/env bash
# Deploy SEKT to Google Cloud (project sekt-ai). Usage:
#   deploy/deploy.sh            build image + deploy worker, API, website and rules
#   deploy/deploy.sh --no-build reuse the newest image (website/config changes only)
#   STAGING=1 deploy/deploy.sh  the staging copy: sekt-api-staging / sekt-worker-staging, bucket sekt-ai-staging,
#                               Firestore collections stg_*, Dodo test mode, https://sekt-staging.web.app and the
#                               test upgrade button (api/staging.py). Live data, live payments and the live site
#                               are never touched.
# Every deploy is a new Cloud Run revision and a new Hosting release, so rollbacks are one command (see README).
set -euo pipefail
cd "$(dirname "$0")/.."

P=sekt-ai
R=us-central1
NUM=210932987987
SA=sekt-run@$P.iam.gserviceaccount.com
BUCKET=sekt-ai.firebasestorage.app
REPO=$R-docker.pkg.dev/$P/sekt/app
WORKER_URL=https://sekt-worker-$NUM.$R.run.app
API_URL=https://sekt-api-$NUM.$R.run.app
PAY_MODE=${PAY_MODE:-live}  # sandbox | live: Dodo test or live mode (live needs the dodo-* secrets; without them checkout says "not configured")
BILLING=${BILLING:-0}  # 0: only admins and testers can check out; 1: everyone can buy (only once Dodo live is approved and the owner says so)
OWN_AUTH_DOMAIN=${OWN_AUTH_DOMAIN:-1}  # Google sign-in runs on sektvideo.com (redirect URIs added 2026-10-27)
ORIGINS="https://sektvideo.com,https://www.sektvideo.com,https://sekt-ai.web.app,https://sekt-ai.firebaseapp.com,https://app.sektvideo.com"  # last: the Android app (Capacitor WebView origin)
STAGING=${STAGING:-0}
SFX=""; SITE=$P; EXTRA_ENVS=""; LIB_VOL=()
if [[ $STAGING == 1 ]]; then
  SFX=-staging; SITE=sekt-staging
  LIVE_BUCKET=$BUCKET; BUCKET=sekt-ai-staging
  WORKER_URL=https://sekt-worker$SFX-$NUM.$R.run.app
  API_URL=https://sekt-api$SFX-$NUM.$R.run.app
  PAY_MODE=sandbox; BILLING=1; OWN_AUTH_DOMAIN=0
  ORIGINS="https://$SITE.web.app,https://$SITE.firebaseapp.com"
  # lifecycle emails link to the staging site and send fewer a day (staging and live share the Resend free tier)
  EXTRA_ENVS="SEKT_STAGING=1,SEKT_LIBRARY_DIR=/mnt/library/library/music,SEKT_SITE_URL=https://$SITE.web.app,SEKT_LIFECYCLE_DAILY_CAP=20"
  # the music library is read from the live bucket, read-only, instead of keeping a second copy
  LIB_VOL=(--add-volume "name=library,type=cloud-storage,bucket=$LIVE_BUCKET,readonly=true,mount-options=implicit-dirs"
    --add-volume-mount "volume=library,mount-path=/mnt/library")
  gcloud storage buckets describe gs://$BUCKET --project $P >/dev/null 2>&1 ||
    gcloud storage buckets create gs://$BUCKET --project $P --location $R --uniform-bucket-level-access
  TMPD=$(mktemp -d)  # gcloud can't read <(...) pipes
  gcloud storage buckets describe gs://$LIVE_BUCKET --format="json(lifecycle_config)" |
    python3 deploy/lifecycle.py > $TMPD/life.json
  python3 -c "import json;c=json.load(open('deploy/bucket-cors.json'));c[0]['origin']='$ORIGINS'.split(',');print(json.dumps(c))" > $TMPD/cors.json
  gcloud storage buckets update gs://$BUCKET --lifecycle-file=$TMPD/life.json --cors-file=$TMPD/cors.json >/dev/null
  gcloud storage buckets add-iam-policy-binding gs://$BUCKET --member="serviceAccount:$SA" --role=roles/storage.objectAdmin >/dev/null
  rm -rf $TMPD
fi

if [[ "${1:-}" != "--no-build" ]]; then
  # every file the backend ships with must be in the upload (a missing data file once broke sign-in)
  UPLOAD=$(gcloud meta list-files-for-upload .)
  for f in $(git ls-files backend/app assets | grep -v '\.md$'); do
    grep -qxF "$f" <<<"$UPLOAD" || { echo "✘ $f would be left out of the deploy (check .gcloudignore)"; exit 1; }
  done
  TAG=$(git rev-parse --short HEAD)-$(date +%Y%m%d%H%M)
  gcloud builds submit --project $P --region $R --tag $REPO:$TAG --timeout=40m . < /dev/null
  IMG=$REPO:$TAG
else
  IMG=$(gcloud artifacts docker images list $REPO --project $P --sort-by=~UPDATE_TIME --limit=1 --format="value(IMAGE,DIGEST)" | awk '{print $1"@"$2}')
fi
echo "image: $IMG"

# Render lanes (Cloud Tasks, free tier: 1M operations a month). sekt-jobs: everything, two at a time (= the worker's
# two instances). sekt-jobs-free: free-plan exports, one at a time, so a paid export always finds a free worker.
# Both lanes together may dispatch 3 tasks to 2 instances: a busy worker answers 429 and the task is retried with
# backoff (safe: jobs.claim runs a job once and acknowledges repeats).
RETRY="--max-attempts=40 --max-retry-duration=10800s --min-backoff=15s --max-backoff=120s"
for Q in "sekt-jobs 2" "sekt-jobs-free 1"; do
  read -r QN QC <<<"$Q"
  if gcloud tasks queues describe $QN --location $R --project $P >/dev/null 2>&1; then
    gcloud tasks queues update $QN --location $R --project $P --max-concurrent-dispatches $QC $RETRY >/dev/null
  else
    gcloud tasks queues create $QN --location $R --project $P --max-concurrent-dispatches $QC $RETRY \
      --max-dispatches-per-second 1 >/dev/null
  fi
done
if [[ $STAGING != 1 ]]; then  # the export chunk cache (render-cache/) expires after 7 days
  TMPL=$(mktemp)
  gcloud storage buckets describe gs://$BUCKET --format="json(lifecycle_config)" | python3 deploy/lifecycle.py > $TMPL
  gcloud storage buckets update gs://$BUCKET --lifecycle-file=$TMPL >/dev/null
  rm -f $TMPL
fi

COMMON=(--project $P --region $R --image "$IMG" --service-account $SA --execution-environment gen2
  --add-volume "name=media,type=cloud-storage,bucket=$BUCKET,mount-options=implicit-dirs"
  --add-volume-mount "volume=media,mount-path=/mnt/media"
  "${LIB_VOL[@]}" --min-instances 0 --max-instances 2)
SECRETS="SEKT_APP_SECRET=sekt-app-secret:latest"
ENVS="SEKT_SERVICE_ACCOUNT=$SA,SEKT_WORKER_URL=$WORKER_URL,SEKT_PUBLIC_API=$API_URL,SEKT_BUCKET=$BUCKET,SEKT_TASKS_QUEUE_FREE=sekt-jobs-free${EXTRA_ENVS:+,$EXTRA_ENVS}"

# Worker: private, one heavy job at a time per instance, long timeout (Cloud Tasks waits up to 30 min).
# It also gets the AI key: after analysis it asks Claude Haiku what is in each shot (ai/vision.py, ~$0.001 a clip).
WORKER_SECRETS=$SECRETS
if gcloud secrets describe sekt-anthropic-key --project $P >/dev/null 2>&1; then
  WORKER_SECRETS="$WORKER_SECRETS,SEKT_ANTHROPIC_KEY=sekt-anthropic-key:latest"
fi
# ...and the SMTP password: "your video is ready" is emailed from the export job when SEKT isn't open (lifecycle.py)
if gcloud secrets describe sekt-smtp-password --project $P >/dev/null 2>&1; then
  WORKER_SECRETS="$WORKER_SECRETS,SEKT_SMTP_PASSWORD=sekt-smtp-password:latest"
fi
# publishing (prompt 05, 5.1): each platform switches on once its developer app's secrets exist
PUB_SECRETS=""
for PS in "youtube-client-id:SEKT_YOUTUBE_CLIENT_ID" "youtube-client-secret:SEKT_YOUTUBE_CLIENT_SECRET" \
          "instagram-app-id:SEKT_INSTAGRAM_APP_ID" "instagram-app-secret:SEKT_INSTAGRAM_APP_SECRET" \
          "tiktok-client-key:SEKT_TIKTOK_CLIENT_KEY" "tiktok-client-secret:SEKT_TIKTOK_CLIENT_SECRET"; do
  if gcloud secrets describe "sekt-${PS%%:*}" --project $P >/dev/null 2>&1; then
    PUB_SECRETS="$PUB_SECRETS,${PS##*:}=sekt-${PS%%:*}:latest"
  fi
done
WORKER_SECRETS="$WORKER_SECRETS$PUB_SECRETS"
gcloud run deploy sekt-worker$SFX "${COMMON[@]}" --set-secrets "$WORKER_SECRETS" --no-allow-unauthenticated \
  --cpu 4 --memory 8Gi --concurrency 1 --timeout 3600 \
  --set-env-vars "SEKT_ROLE=worker,$ENVS" --quiet
gcloud run services add-iam-policy-binding sekt-worker$SFX --project $P --region $R \
  --member="serviceAccount:$SA" --role=roles/run.invoker --quiet >/dev/null

# Email verification codes switch on once the SMTP password secret exists (until then: Firebase's link)
API_SECRETS=$SECRETS
if gcloud secrets describe sekt-smtp-password --project $P >/dev/null 2>&1; then
  API_SECRETS="$API_SECRETS,SEKT_SMTP_PASSWORD=sekt-smtp-password:latest"
fi
# AI edits run on SEKT's Anthropic key (paid for with credits); the daily budget pauses AI before the org limit
if gcloud secrets describe sekt-anthropic-key --project $P >/dev/null 2>&1; then
  API_SECRETS="$API_SECRETS,SEKT_ANTHROPIC_KEY=sekt-anthropic-key:latest"
fi
if gcloud secrets describe sekt-anthropic-paid-key --project $P >/dev/null 2>&1; then
  API_SECRETS="$API_SECRETS,SEKT_ANTHROPIC_PAID_KEY=sekt-anthropic-paid-key:latest"  # paying users' own pool
fi
AI_DAILY_BUDGET=${AI_DAILY_BUDGET:-1}  # paid pool, USD a day
FREE_AI_DAILY_BUDGET=${FREE_AI_DAILY_BUDGET:-0.5}  # free sign-up credits pool, USD a day
# Dodo Payments (merchant of record): dodo-api-key / dodo-webhook-secret for live, dodo-test-* for test mode. The
# webhook secret (whsec_...) is the endpoint's signing key from Dodo's dashboard. The catalog: python -m app.dodo_catalog
DD=dodo; [[ $PAY_MODE == sandbox ]] && DD=dodo-test
if gcloud secrets describe "$DD-api-key" --project "$P" >/dev/null 2>&1 && gcloud secrets describe "$DD-webhook-secret" --project "$P" >/dev/null 2>&1; then
  API_SECRETS="$API_SECRETS,SEKT_DODO_API_KEY=$DD-api-key:latest,SEKT_DODO_WEBHOOK_SECRET=$DD-webhook-secret:latest"
fi

# Google Play Billing (api/play.py): the key in the Pub/Sub push URL for renewals/refunds; purchases in the app open
# with PLAY_BILLING=1 once the products exist in Play Console (testers can always buy)
if gcloud secrets describe sekt-play-rtdn-key --project $P >/dev/null 2>&1; then
  API_SECRETS="$API_SECRETS,SEKT_PLAY_RTDN_KEY=sekt-play-rtdn-key:latest"
fi
PLAY_BILLING=${PLAY_BILLING:-0}

# API: public, light, scales to zero
API_SECRETS="$API_SECRETS$PUB_SECRETS"
gcloud run deploy sekt-api$SFX "${COMMON[@]}" --set-secrets "$API_SECRETS" --allow-unauthenticated \
  --cpu 1 --memory 2Gi --concurrency 20 --timeout 300 --cpu-boost \
  --set-env-vars "^|^SEKT_ROLE=api|SEKT_SERVICE_ACCOUNT=$SA|SEKT_WORKER_URL=$WORKER_URL|SEKT_BUCKET=$BUCKET|SEKT_TASKS_QUEUE_FREE=sekt-jobs-free|SEKT_ORIGINS=$ORIGINS|SEKT_PUBLIC_API=$API_URL|SEKT_PAY_MODE=$PAY_MODE|SEKT_AI_DAILY_BUDGET=$AI_DAILY_BUDGET|SEKT_FREE_AI_DAILY_BUDGET=$FREE_AI_DAILY_BUDGET|SEKT_BILLING=$BILLING|SEKT_PLAY_BILLING=$PLAY_BILLING${EXTRA_ENVS:+|${EXTRA_ENVS//,/|}}" \
  --quiet

# Lifecycle emails (lifecycle.py): Cloud Scheduler calls the API's sweep every 3 hours with an OIDC token for the SEKT
# service account. Free tier: 3 Scheduler jobs per billing account (this is one per environment).
JOB=sekt-lifecycle$SFX
SCHED=(--project $P --location $R --schedule "15 */3 * * *" --time-zone UTC --uri "$API_URL/internal/lifecycle"
  --http-method POST --oidc-service-account-email "$SA" --oidc-token-audience "$API_URL" --attempt-deadline 300s)
if gcloud scheduler jobs describe $JOB --project $P --location $R >/dev/null 2>&1; then
  gcloud scheduler jobs update http $JOB "${SCHED[@]}" --quiet >/dev/null
else
  gcloud scheduler jobs create http $JOB "${SCHED[@]}" --quiet >/dev/null
fi

# Website
# OWN_AUTH_DOMAIN=1 once https://sektvideo.com/__/auth/handler is on the Google OAuth client's redirect URIs
# GADS_SIGNUP_LABEL: the "Sign-up" conversion action's label from Google Ads (the part after "AW-…/")
(cd frontend && VITE_API_BASE=$API_URL VITE_OWN_AUTH_DOMAIN=${OWN_AUTH_DOMAIN:-0} VITE_GADS_SIGNUP_LABEL=${GADS_SIGNUP_LABEL:-} npm run build)
CSP="default-src 'self'; script-src 'self' https://apis.google.com https://www.gstatic.com https://www.google.com https://www.recaptcha.net https://www.googletagmanager.com https://www.googleadservices.com https://googleads.g.doubleclick.net; \
style-src 'self' 'unsafe-inline' https://fonts.googleapis.com; font-src 'self' https://fonts.gstatic.com; \
img-src 'self' data: blob: $API_URL https://storage.googleapis.com https://*.googleusercontent.com https://www.googletagmanager.com https://googleads.g.doubleclick.net https://www.google.com https://www.google.co.za https://www.google.co.uk https://www.google.ie https://www.google.ca https://www.google.com.au https://www.google.co.nz; \
media-src 'self' blob: $API_URL https://storage.googleapis.com; \
connect-src 'self' $API_URL https://storage.googleapis.com https://identitytoolkit.googleapis.com https://securetoken.googleapis.com https://www.googleapis.com https://www.google.com https://recaptchaenterprise.googleapis.com https://www.googletagmanager.com https://*.doubleclick.net https://www.googleadservices.com https://pagead2.googlesyndication.com; \
frame-src https://sekt-ai.firebaseapp.com https://sektvideo.com https://www.sektvideo.com https://accounts.google.com https://apis.google.com https://www.google.com https://recaptcha.google.com https://www.recaptcha.net https://td.doubleclick.net https://www.googletagmanager.com; \
frame-ancestors 'self' https://techlinx.co.za https://www.techlinx.co.za; base-uri 'self'; form-action 'self'; object-src 'none'"
cat > firebase.json <<EOF
{
  "firestore": {"rules": "deploy/firestore.rules", "indexes": "deploy/firestore.indexes.json"},
  "storage": {"rules": "deploy/storage.rules"},
  "hosting": {
    "site": "$SITE",
    "public": "frontend/dist",
    "ignore": ["firebase.json", "**/node_modules/**"],
    "cleanUrls": true,
    "trailingSlash": false,
    "rewrites": [
      {"source": "/w/**", "run": {"serviceId": "sekt-api$SFX", "region": "us-central1"}},
      {"source": "**", "destination": "/index.html"}
    ],
    "headers": [
      {"source": "**", "headers": [
        {"key": "Content-Security-Policy", "value": "$CSP"},
        {"key": "Strict-Transport-Security", "value": "max-age=31536000; includeSubDomains"},
        {"key": "X-Content-Type-Options", "value": "nosniff"},
        {"key": "Referrer-Policy", "value": "strict-origin-when-cross-origin"},
        {"key": "Permissions-Policy", "value": "camera=(), microphone=(), geolocation=()"},
        {"key": "Cross-Origin-Opener-Policy", "value": "same-origin-allow-popups"}
      ]},
      {"source": "/assets/**", "headers": [{"key": "Cache-Control", "value": "public, max-age=31536000, immutable"}]},
      {"source": "/index.html", "headers": [{"key": "Cache-Control", "value": "no-cache"}]}
    ]
  }
}
EOF
# firebase-tools uses the gcloud application-default login (its own login token expires)
ADC=$HOME/.config/gcloud/application_default_credentials.json
[[ -f $ADC && -z "${GOOGLE_APPLICATION_CREDENTIALS:-}" ]] && export GOOGLE_APPLICATION_CREDENTIALS=$ADC
# on slow links Node's fetch gives up on Google's token server too early ("Failed to authenticate")
export NODE_OPTIONS="${NODE_OPTIONS:-} --no-network-family-autoselection --dns-result-order=ipv4first"
ONLY=hosting,firestore:rules,storage; [[ $STAGING == 1 ]] && ONLY=hosting  # staging shares the live rules
npx --yes firebase-tools@14 deploy --project $P --only $ONLY --non-interactive
# smoke test: the API must report healthy (it checks its bundled data files too)
for i in 1 2 3; do
  CODE=$(curl -s -o /tmp/sekt-health.json -w "%{http_code}" "$API_URL/api/health") && [[ $CODE == 200 ]] && break
  sleep 5
done
if [[ $CODE != 200 ]]; then echo "✘ API health check failed ($CODE): $(cat /tmp/sekt-health.json)"; exit 1; fi
echo "✔ Deployed. Website: https://$SITE.web.app  API: $API_URL"
