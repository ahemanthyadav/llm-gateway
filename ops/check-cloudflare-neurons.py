#!/usr/bin/env python3
"""
check-cloudflare-neurons.py — Monitor Cloudflare Workers AI Neuron usage.

Queries Cloudflare's GraphQL Analytics API (`aiInferenceAdaptiveGroups`) for
today's UTC Neuron consumption and warns when approaching the 10,000/day free
tier limit. Requires an API token with Account Analytics Read permission.

Env vars (never hardcoded):
    CLOUDFLARE_ACCOUNT_ID   Cloudflare account ID
    CLOUDFLARE_API_KEY      Cloudflare API token (or CLOUDFLARE_API_TOKEN)

Usage:
    python3 ops/check-cloudflare-neurons.py
"""

import json
import os
import sys
import urllib.error
import urllib.request
from datetime import datetime, timezone

ACCOUNT_ID = os.environ.get("CLOUDFLARE_ACCOUNT_ID", "").strip()
API_TOKEN = os.environ.get("CLOUDFLARE_API_KEY", os.environ.get("CLOUDFLARE_API_TOKEN", "")).strip()

DAILY_LIMIT = 10_000  # Neurons per day on Workers Free
WARNING_THRESHOLD = 0.70  # 70%
CRITICAL_THRESHOLD = 0.90  # 90%

GRAPHQL_QUERY = """
query($accountTag: String!, $date: Date!) {
    viewer {
        accounts(filter: {accountTag: $accountTag}) {
            aiInferenceAdaptiveGroups(
                limit: 1000
                filter: {date: $date}
            ) {
                dimensions {
                    model
                }
                sum {
                    totalNeurons
                }
            }
        }
    }
}
"""


def fetch_neuron_usage():
    """Query Cloudflare GraphQL API for today's Neuron usage."""
    if not ACCOUNT_ID:
        print("ERROR: CLOUDFLARE_ACCOUNT_ID not set", file=sys.stderr)
        sys.exit(2)
    if not API_TOKEN:
        print("ERROR: CLOUDFLARE_API_KEY (or CLOUDFLARE_API_TOKEN) not set", file=sys.stderr)
        sys.exit(2)

    today_utc = datetime.now(timezone.utc).strftime("%Y-%m-%d")

    payload = {
        "query": GRAPHQL_QUERY,
        "variables": {
            "accountTag": ACCOUNT_ID,
            "date": today_utc,
        },
    }

    req = urllib.request.Request(
        "https://api.cloudflare.com/client/v4/graphql",
        data=json.dumps(payload).encode(),
        headers={
            "Authorization": f"Bearer {API_TOKEN}",
            "Content-Type": "application/json",
        },
    )

    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            result = json.loads(r.read().decode())
    except urllib.error.HTTPError as e:
        print(f"WARNING: Could not fetch Neuron usage from Cloudflare (HTTP {e.code})", file=sys.stderr)
        return None
    except Exception as e:
        print(f"WARNING: Could not fetch Neuron usage: {type(e).__name__}: {e}", file=sys.stderr)
        return None

    if result.get("errors"):
        msg = result["errors"][0].get("message", "unknown")
        print(f"WARNING: Cloudflare GraphQL error: {msg}", file=sys.stderr)
        return None

    try:
        accounts = result["data"]["viewer"]["accounts"]
        groups = accounts[0]["aiInferenceAdaptiveGroups"] if accounts else []
    except (KeyError, TypeError, IndexError):
        print("WARNING: Unexpected Cloudflare GraphQL response structure", file=sys.stderr)
        return None

    total_neurons = sum(int(entry.get("sum", {}).get("totalNeurons") or 0) for entry in groups)
    remaining = max(0, DAILY_LIMIT - total_neurons)
    pct_used = total_neurons / DAILY_LIMIT

    return total_neurons, remaining, pct_used


def main():
    result = fetch_neuron_usage()

    if result is None:
        print("\nWARNING: Could not determine Neuron usage automatically.")
        print("Check the Cloudflare dashboard under Workers AI for your account.")
        sys.exit(1)

    used, remaining, pct_used = result

    print("Cloudflare Workers AI Neuron Usage (today, UTC):")
    print(f"  Used:      {used:,} Neurons ({pct_used:.1%} of {DAILY_LIMIT:,})")
    print(f"  Remaining: {remaining:,} Neurons")
    print("  Resets:    00:00 UTC")

    if pct_used >= CRITICAL_THRESHOLD:
        print(f"\nCRITICAL: {pct_used:.0%} of daily Neuron budget used!")
        print("  Consider routing chat tasks to NVIDIA/Groq until 00:00 UTC reset.")
        sys.exit(2)
    elif pct_used >= WARNING_THRESHOLD:
        print(f"\nWARNING: {pct_used:.0%} of daily Neuron budget used.")
        print("  Monitor closely; Cloudflare may be nearing daily limit.")
        sys.exit(1)
    else:
        print(f"\nOK: {pct_used:.0%} of daily Neuron budget used.")
        sys.exit(0)


if __name__ == "__main__":
    main()
