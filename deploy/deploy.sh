#!/usr/bin/env bash
# Deploy SEKT to Google Cloud (project sekt-ai). Usage:
#   deploy/deploy.sh            build image + deploy worker, API, website and rules
#   deploy/deploy.sh --no-build reuse the newest image (website/config changes only)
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
PAYFAST_MODE=${PAYFAST_MODE:-live}  # sandbox | live (live needs the payfast-* secrets)
BILLING=${BILLING:-1}  # 1: everyone can buy plans and credit packs; 0: only admins and testers
OWN_AUTH_DOMAIN=${OWN_AUTH_DOMAIN:-1}  # Google sign-in runs on sektvideo.com (redirect URIs added 2026-10-27)
ORIGINS="https://sektvideo.com,https://www.sektvideo.com,https://sekt-ai.web.app,https://sekt-ai.firebaseapp.com,https://app.sektvideo.com"  # last: the Android app (Capacitor WebView origin)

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

COMMON=(--project $P --region $R --image "$IMG" --service-account $SA --execution-environment gen2
  --add-volume "name=media,type=cloud-storage,bucket=$BUCKET,mount-options=implicit-dirs"
  --add-volume-mount "volume=media,mount-path=/mnt/media"
  --min-instances 0 --max-instances 2)
SECRETS="SEKT_APP_SECRET=sekt-app-secret:latest"
ENVS="SEKT_SERVICE_ACCOUNT=$SA,SEKT_WORKER_URL=$WORKER_URL,SEKT_BUCKET=$BUCKET"

# Worker: private, one heavy job at a time per instance, long timeout (Cloud Tasks waits up to 30 min).
# It also gets the AI key: after analysis it asks Claude Haiku what is in each shot (ai/vision.py, ~$0.001 a clip).
WORKER_SECRETS=$SECRETS
if gcloud secrets describe sekt-anthropic-key --project $P >/dev/null 2>&1; then
  WORKER_SECRETS="$WORKER_SECRETS,SEKT_ANTHROPIC_KEY=sekt-anthropic-key:latest"
fi
gcloud run deploy sekt-worker "${COMMON[@]}" --set-secrets "$WORKER_SECRETS" --no-allow-unauthenticated \
  --cpu 4 --memory 8Gi --concurrency 1 --timeout 3600 \
  --set-env-vars "SEKT_ROLE=worker,$ENVS" --quiet
gcloud run services add-iam-policy-binding sekt-worker --project $P --region $R \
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
# PayFast details: payfast-* secrets for live, payfast-sandbox-* for the sandbox (your own free sandbox account)
PF=payfast; [[ $PAYFAST_MODE == sandbox ]] && PF=payfast-sandbox
if gcloud secrets describe $PF-passphrase --project $P >/dev/null 2>&1; then
  API_SECRETS="$API_SECRETS,SEKT_PAYFAST_MERCHANT_ID=$PF-merchant-id:latest,SEKT_PAYFAST_MERCHANT_KEY=$PF-merchant-key:latest,SEKT_PAYFAST_PASSPHRASE=$PF-passphrase:latest"
fi

# Google Play Billing (api/play.py): the key in the Pub/Sub push URL for renewals/refunds; purchases in the app open
# with PLAY_BILLING=1 once the products exist in Play Console (testers can always buy)
if gcloud secrets describe sekt-play-rtdn-key --project $P >/dev/null 2>&1; then
  API_SECRETS="$API_SECRETS,SEKT_PLAY_RTDN_KEY=sekt-play-rtdn-key:latest"
fi
PLAY_BILLING=${PLAY_BILLING:-0}

# API: public, light, scales to zero
gcloud run deploy sekt-api "${COMMON[@]}" --set-secrets "$API_SECRETS" --allow-unauthenticated \
  --cpu 1 --memory 2Gi --concurrency 20 --timeout 300 --cpu-boost \
  --set-env-vars "^|^SEKT_ROLE=api|SEKT_SERVICE_ACCOUNT=$SA|SEKT_WORKER_URL=$WORKER_URL|SEKT_BUCKET=$BUCKET|SEKT_ORIGINS=$ORIGINS|SEKT_PUBLIC_API=$API_URL|SEKT_PAYFAST=$PAYFAST_MODE|SEKT_AI_DAILY_BUDGET=$AI_DAILY_BUDGET|SEKT_FREE_AI_DAILY_BUDGET=$FREE_AI_DAILY_BUDGET|SEKT_BILLING=$BILLING|SEKT_PLAY_BILLING=$PLAY_BILLING" \
  --quiet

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
frame-ancestors 'none'; base-uri 'self'; form-action 'self' https://sandbox.payfast.co.za https://www.payfast.co.za; object-src 'none'"
cat > firebase.json <<EOF
{
  "firestore": {"rules": "deploy/firestore.rules", "indexes": "deploy/firestore.indexes.json"},
  "storage": {"rules": "deploy/storage.rules"},
  "hosting": {
    "public": "frontend/dist",
    "ignore": ["firebase.json", "**/node_modules/**"],
    "cleanUrls": true,
    "trailingSlash": false,
    "rewrites": [{"source": "**", "destination": "/index.html"}],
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
npx --yes firebase-tools@14 deploy --project $P --only hosting,firestore:rules,storage --non-interactive
# smoke test: the API must report healthy (it checks its bundled data files too)
for i in 1 2 3; do
  CODE=$(curl -s -o /tmp/sekt-health.json -w "%{http_code}" "$API_URL/api/health") && [[ $CODE == 200 ]] && break
  sleep 5
done
if [[ $CODE != 200 ]]; then echo "✘ API health check failed ($CODE): $(cat /tmp/sekt-health.json)"; exit 1; fi
echo "✔ Deployed. Website: https://$P.web.app  API: $API_URL"
