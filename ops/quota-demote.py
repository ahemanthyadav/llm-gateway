#!/usr/bin/env python3
"""
quota-demote.py — Automatically throttle/restore Cloudflare models based on Neuron usage.

Queries Cloudflare's GraphQL Analytics API (`aiInferenceAdaptiveGroups`) for today's UTC
Neuron consumption. If >= 90% used, lowers active Cloudflare deployment RPM caps to 1 in
config/litellm.yaml (avoiding rpm=0 which LiteLLM treats as unset/unlimited) and redeploys
so traffic spills over to NVIDIA/Groq/Google/Ollama. When usage drops below 70% (e.g., after
the 00:00 UTC reset), restores original RPM values.

Env vars (never hardcoded):
    CLOUDFLARE_ACCOUNT_ID   Cloudflare account ID
    CLOUDFLARE_API_KEY      Cloudflare API token (or CLOUDFLARE_API_TOKEN)

Usage:
    python3 ops/quota-demote.py [--dry-run]
"""

import argparse
import json
import os
import re
import subprocess
import sys
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
CONFIG_PATH = REPO_ROOT / "config" / "litellm.yaml"
STATE_PATH = REPO_ROOT / "ops" / "cloudflare-quota-state.json"

ACCOUNT_ID = os.environ.get("CLOUDFLARE_ACCOUNT_ID", "").strip()
API_TOKEN = os.environ.get("CLOUDFLARE_API_KEY", os.environ.get("CLOUDFLARE_API_TOKEN", "")).strip()

DAILY_LIMIT = 10_000
DEMOTE_THRESHOLD = 0.90
RESTORE_THRESHOLD = 0.70
DEMOTED_RPM = 1  # Keep positive (> 0); rpm=0 can be treated as unlimited by LiteLLM

# Active Cloudflare deployments in config/litellm.yaml -> their default rpm
CLOUDFLARE_MODELS = {
    "cloudflare-llama-3.1-8b": 300,
    "cloudflare-gpt-oss-120b": 300,
    "cloudflare-gpt-oss-20b": 300,
}

GRAPHQL_QUERY = """
query($accountTag: String!, $date: Date!) {
    viewer {
        accounts(filter: {accountTag: $accountTag}) {
            aiInferenceAdaptiveGroups(
                limit: 1000
                filter: {date: $date}
            ) {
                sum {
                    totalNeurons
                }
            }
        }
    }
}
"""


def get_neuron_usage():
    """Query Cloudflare GraphQL API for today's Neuron usage."""
    if not ACCOUNT_ID or not API_TOKEN:
        print("WARNING: CLOUDFLARE_ACCOUNT_ID or CLOUDFLARE_API_KEY not set — cannot check usage", file=sys.stderr)
        return None

    today_utc = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    payload = {
        "query": GRAPHQL_QUERY,
        "variables": {"accountTag": ACCOUNT_ID, "date": today_utc},
    }

    req = urllib.request.Request(
        "https://api.cloudflare.com/client/v4/graphql",
        data=json.dumps(payload).encode(),
        headers={"Authorization": f"Bearer {API_TOKEN}", "Content-Type": "application/json"},
    )

    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            result = json.loads(r.read().decode())
    except urllib.error.HTTPError as e:
        body = e.read().decode(errors="replace")[:200]
        print(f"WARNING: GraphQL query failed (HTTP {e.code}): {body}", file=sys.stderr)
        return None
    except Exception as e:
        print(f"WARNING: GraphQL query failed: {type(e).__name__}: {e}", file=sys.stderr)
        return None

    if result.get("errors"):
        print(f"WARNING: GraphQL errors: {result['errors']}", file=sys.stderr)
        return None

    try:
        accounts = result["data"]["viewer"]["accounts"]
        entries = accounts[0]["aiInferenceAdaptiveGroups"] if accounts else []
    except (KeyError, TypeError, IndexError):
        print("WARNING: Unexpected GraphQL response structure", file=sys.stderr)
        return None

    return sum(int(entry.get("sum", {}).get("totalNeurons") or 0) for entry in entries)


def load_state():
    if STATE_PATH.exists():
        return json.loads(STATE_PATH.read_text(encoding="utf-8"))
    return {m: rpm for m, rpm in CLOUDFLARE_MODELS.items()}


def save_state(state):
    STATE_PATH.write_text(json.dumps(state, indent=2) + "\n", encoding="utf-8")


def set_rpm_in_config(model_name: str, rpm: int, config_path: Path = CONFIG_PATH) -> bool:
    """Replace `rpm: <n>` strictly inside the named model_list entry (never crosses entries or comments)."""
    lines = config_path.read_text(encoding="utf-8").splitlines(keepends=True)
    header_re = re.compile(rf"^\s*-\s+model_name:\s+{re.escape(model_name)}(?:\s+#.*|\s*)$")
    next_entry_re = re.compile(r"^\s*-\s+model_name:\s+")
    rpm_re = re.compile(r"(\brpm:\s*)\d+")

    in_target = False
    updated = False
    for i, line in enumerate(lines):
        if header_re.match(line):
            in_target = True
            continue
        if in_target:
            if next_entry_re.match(line) or (line.strip() and not line.startswith(" ")):
                break
            if line.lstrip().startswith("#"):
                continue
            new_line, count = rpm_re.subn(rf"\g<1>{rpm}", line, count=1)
            if count:
                lines[i] = new_line
                updated = True
                break

    if not updated:
        print(f"WARNING: Could not find active rpm for {model_name} in {config_path}", file=sys.stderr)
        return False

    config_path.write_text("".join(lines), encoding="utf-8")
    return True


def deploy() -> bool:
    """Run ops/deploy.sh to apply config changes."""
    result = subprocess.run(
        ["bash", "ops/deploy.sh"],
        cwd=str(REPO_ROOT),
        capture_output=True,
        text=True,
        timeout=660,
    )
    if result.returncode != 0:
        print(f"ERROR: deploy.sh failed: {result.stderr[-500:]}", file=sys.stderr)
        return False
    print("INFO: deploy.sh completed successfully")
    return True


def main():
    parser = argparse.ArgumentParser(description="Throttle or restore Cloudflare models based on Neuron usage")
    parser.add_argument("--dry-run", action="store_true", help="Print action without modifying config or deploying")
    args = parser.parse_args()

    used = get_neuron_usage()
    if used is None:
        print("WARNING: Cannot determine Neuron usage — skipping demotion decision")
        sys.exit(0)

    pct = used / DAILY_LIMIT
    print(f"Cloudflare Neuron usage: {used:,} / {DAILY_LIMIT:,} ({pct:.1%})")

    state = load_state()
    was_demoted = any(state.get(m, rpm) <= DEMOTED_RPM for m, rpm in CLOUDFLARE_MODELS.items())

    if pct >= DEMOTE_THRESHOLD and not was_demoted:
        if args.dry_run:
            print(f"[dry-run] Would throttle Cloudflare models to rpm={DEMOTED_RPM} and run ops/deploy.sh")
            return
        print(f"ACTION: Throttling Cloudflare models (rpm -> {DEMOTED_RPM})")
        for model_name in CLOUDFLARE_MODELS:
            set_rpm_in_config(model_name, DEMOTED_RPM)
            state[model_name] = DEMOTED_RPM
        state["demoted_at"] = datetime.now(timezone.utc).isoformat()
        save_state(state)
        if not deploy():
            sys.exit(1)
        print("INFO: Cloudflare models throttled. Traffic spills over to NVIDIA/Groq/Google/Ollama.")

    elif pct < RESTORE_THRESHOLD and was_demoted:
        if args.dry_run:
            print("[dry-run] Would restore Cloudflare models to default RPMs and run ops/deploy.sh")
            return
        print("ACTION: Restoring Cloudflare models (rpm -> original)")
        for model_name, original_rpm in CLOUDFLARE_MODELS.items():
            set_rpm_in_config(model_name, original_rpm)
            state[model_name] = original_rpm
        state["demoted_at"] = None
        state["restored_at"] = datetime.now(timezone.utc).isoformat()
        save_state(state)
        if not deploy():
            sys.exit(1)
        print("INFO: Cloudflare models restored.")

    else:
        print("INFO: No action needed.")


if __name__ == "__main__":
    main()
