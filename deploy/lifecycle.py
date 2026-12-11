"""Reads `gcloud storage buckets describe --format=json(lifecycle_config)` on stdin and prints the bucket's
lifecycle rules plus the 7-day rule for the export chunk cache (render-cache/) and the 1-day rule for free tool runs (tools/), for --lifecycle-file."""
import json
import sys

rules = (json.load(sys.stdin).get("lifecycle_config") or {}).get("rule") or []
if not any("render-cache/" in (r.get("condition") or {}).get("matchesPrefix", []) for r in rules):
    rules.append({"action": {"type": "Delete"}, "condition": {"age": 7, "matchesPrefix": ["render-cache/"]}})
if not any("tools/" in (r.get("condition") or {}).get("matchesPrefix", []) for r in rules):
    # free tool runs (api/tools.py): uploads and results are gone after a day
    rules.append({"action": {"type": "Delete"}, "condition": {"age": 1, "matchesPrefix": ["tools/"]}})
print(json.dumps({"rule": rules}))
