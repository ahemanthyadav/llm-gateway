#!/bin/bash
# failover-drill.sh — prove the gateway's failover mechanics without touching the live config (pending A5, ADR 0004).
#
#   ops/failover-drill.sh          offline drill: runs a throw-away litellm Router INSIDE the gateway pod (same
#                                  litellm version, the live router_settings from the mounted config) over drill-only
#                                  groups: a dead endpoint, an rpm:1 mock, a last mock. No provider call, no config
#                                  change, nothing to remove afterwards.
#     1. dead endpoint      → call lands on the next group in the chain
#     2. next group at rpm  → skipped proactively (no call made), lands on the third
#   ops/failover-drill.sh --live   also sends rpm+4 calls (3 s apart, one minute bucket) to the REAL proxy's fast-json (rpm 5): they
#                                  must spill over to fast-json.2 instead of returning 429. ~8 NVIDIA free calls.
set -euo pipefail
export KUBECONFIG="${KUBECONFIG:-$HOME/.kube/pi-cluster.yaml}"
LIVE=${1:-}

kubectl -n llm exec -i deploy/llm-gateway -- python - "$LIVE" <<'EOF'
import asyncio, json, os, sys, time, urllib.error, urllib.request
import yaml
from litellm import Router

live = sys.argv[1] == "--live"
cfg = yaml.safe_load(open("/app/config/litellm.yaml"))
rs = dict(cfg.get("router_settings", {}))
ok = True
def check(name, cond, detail=""):
    global ok
    ok &= bool(cond)
    print(("PASS " if cond else "FAIL ") + name + (f"  ({detail})" if detail else ""), flush=True)

router = Router(
    model_list=[
        {"model_name": "drill", "litellm_params": {"model": "openai/drill-dead", "api_base": "http://127.0.0.1:9/v1",
                                                    "api_key": "unused", "timeout": 3}},
        {"model_name": "drill.2", "litellm_params": {"model": "openai/drill-2", "mock_response": "LANDED-ON-2",
                                                      "api_key": "unused", "rpm": 1}},
        {"model_name": "drill.3", "litellm_params": {"model": "openai/drill-3", "mock_response": "LANDED-ON-3",
                                                      "api_key": "unused"}},
    ],
    fallbacks=[{"drill": ["drill.2", "drill.3"]}],
    num_retries=0,
    routing_strategy=rs.get("routing_strategy", "usage-based-routing-v2"),
    enable_pre_call_checks=rs.get("enable_pre_call_checks", True),
    allowed_fails=rs.get("allowed_fails", 3),
    cooldown_time=rs.get("cooldown_time", 60),
)
print(f"router: {router.routing_strategy}, live router_settings from the mounted config", flush=True)

async def ask():
    r = await router.acompletion(model="drill", messages=[{"role": "user", "content": "drill"}])
    return r.choices[0].message.content

async def offline():
    t = time.time()
    a = await ask()
    check("1. dead endpoint -> next in chain", a == "LANDED-ON-2", f"{a!r}, {time.time() - t:.1f}s")
    t = time.time()
    b = await ask()
    check("2. next group at its rpm -> skipped, lands on third", b == "LANDED-ON-3", f"{b!r}, {time.time() - t:.1f}s")
asyncio.run(offline())

if live:
    # Paced 3 s apart, inside one wall-clock minute (the rpm bucket): usage-based-routing-v2 updates its rpm counters asynchronously, so a sub-second burst races past
    # the cap (measured 2026-11-12: 7 instant calls all served by the rpm-5 deployment). Real clients are paced.
    # The group name in the response always echoes the REQUEST; the serving deployment is x-litellm-model-id.
    BASE, MASTER = "http://127.0.0.1:4000", os.environ["LITELLM_MASTER_KEY"]
    rpm = next(m["litellm_params"]["rpm"] for m in cfg["model_list"] if m["model_name"] == "fast-json")
    codes, ids, fb = [], [], []
    time.sleep(61 - time.time() % 60)        # rpm is counted per wall-clock minute: keep the burst inside one bucket
    for i in range(rpm + 4):
        body = {"model": "fast-json", "max_tokens": 8, "messages": [{"role": "user", "content": "Reply with: OK"}]}
        req = urllib.request.Request(BASE + "/v1/chat/completions", data=json.dumps(body).encode(),
                                     headers={"Authorization": "Bearer " + MASTER, "Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=120) as r:
                codes.append(r.status); ids.append(r.headers.get("x-litellm-model-id", "?")[:8])
                fb.append(int(r.headers.get("x-litellm-attempted-fallbacks") or 0))
        except urllib.error.HTTPError as e:
            codes.append(e.code); ids.append(None); fb.append(None)
        time.sleep(3)
    print("   live paced burst (status, deployment, fallbacks):", list(zip(codes, ids, fb)), flush=True)
    check(f"3. live: {rpm + 4} paced calls at fast-json rpm {rpm} -> no 429, spill-over to the next group",
          all(c == 200 for c in codes) and any(f for f in fb if f), f"distinct deployments={len(set(ids))}")

print("DRILL-OK" if ok else "DRILL-FAIL")
sys.exit(0 if ok else 1)
EOF
