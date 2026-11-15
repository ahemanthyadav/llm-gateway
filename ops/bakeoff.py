#!/usr/bin/env python3
"""bakeoff.py — ADR 0002 bake-off of the gateway's models on marketdata's real task (pending C5, 2026-11-12).

Same method and code as marketdata's manifests/llm/bakeoff.py (its narrative.narrate + factcheck number/direction
check, unchanged), but needs NO temporary project key or new Secret:
  1. facts   — built READ-ONLY in market-data deploy/telegram-bot (has psycopg + SELECT-only DB creds). narrative's
               main() is never called, so nothing is written.
  2. cloud   — scored inside the gateway pod against 127.0.0.1:4000 with the pod's own key (never leaves the pod),
               one group per distinct model, `disable_fallbacks` so a dead model is not credited to its fallback.
  3. local   — scored on this workstation directly against Ollama (OpenAI-compatible /v1), for models the gateway
               cannot reach yet (Ollama on 127.0.0.1 until pending A2).
Sources are read from ../marketdata at run time and loaded as in-memory modules (no files written in any pod).

  python3 ops/bakeoff.py [--days 10] [--cloud fast-json,fast-json.2,...] [--local qwen3.8-27b,...] [--pause 3]
Prints one line per candidate, a RANKING and a BAKEOFF-JSON line. Writes nothing.
"""
import argparse, json, os, subprocess, sys
from pathlib import Path

MD = Path(__file__).resolve().parents[2] / "marketdata" / "manifests"
SOURCES = {"factcheck": MD / "telegram" / "factcheck.py", "narrative": MD / "llm" / "narrative.py"}
KUBECONFIG = os.environ.get("KUBECONFIG", str(Path.home() / ".kube" / "pi-cluster.yaml"))

# Remote bootstrap: load modules from the JSON payload on stdin into sys.modules, then exec the driver.
BOOT = r"""
import json, sys, types
p = json.load(sys.stdin)
if p.get("stub_psycopg"):
    sys.modules["psycopg"] = types.ModuleType("psycopg")
for name in p["order"]:
    m = types.ModuleType(name); m.__file__ = name + ".py"; sys.modules[name] = m
    exec(compile(p["files"][name], name + ".py", "exec"), m.__dict__)
exec(compile(p["code"], "driver", "exec"), {"ARGS": p["args"]})
"""

FACTS_DRIVER = r"""
import json, narrative as n
conn = n.connect()
with conn.cursor() as cur:
    cur.execute("SELECT DISTINCT ts::date FROM index_prices WHERE ticker='^NSEI' ORDER BY 1 DESC LIMIT %s", (ARGS["days"],))
    days = [r[0] for r in cur.fetchall()]
    out = [[str(d), n.build_facts(cur, d)] for d in days]
conn.close()
print("FACTS-JSON " + json.dumps(out))
"""

# Scores candidates with the exact narrate() + factcheck of marketdata's daily note (ADR 0002 metrics).
SCORE_DRIVER = r"""
import json, os, statistics, time, urllib.error, urllib.request
import narrative as n

def make_asker(model, base, key, extra):
    def ask(messages, _model=None):
        body = {"model": model, "messages": messages, "temperature": 0.2, "max_tokens": 1500,
                "response_format": {"type": "json_object"}}
        body.update(extra)
        req = urllib.request.Request(base.rstrip("/") + "/chat/completions", data=json.dumps(body).encode(),
                                     headers={"Authorization": "Bearer " + key, "Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=300) as r:
                data = json.load(r)
        except (urllib.error.URLError, TimeoutError, ValueError) as exc:
            detail = exc.read().decode()[:200] if isinstance(exc, urllib.error.HTTPError) else str(exc)
            raise RuntimeError(f"unavailable: {detail}") from exc
        raw = n.strip_fences(data["choices"][0]["message"]["content"] or "")
        try:
            summary = json.loads(raw)["summary"].strip()
        except (ValueError, KeyError, TypeError, AttributeError):
            summary = raw.strip()
        return summary, data.get("model", "?")
    return ask

def run_one(facts, ask):
    first = {}
    def timed(msgs):
        t = time.time()
        out = ask(msgs)
        first.setdefault("latency", time.time() - t)
        # an empty / over-long reply is NOT a pass (marketdata's bakeoff.py counted "" as one: no bad numbers)
        first.setdefault("ok", bool(out[0]) and len(out[0]) <= 900
                         and not n.bad_numbers(out[0], facts) and not n.wrong_directions(out[0], facts))
        return out
    status, summary, _m, _a, detail = n.narrate(facts, timed)
    return {"first_ok": bool(first.get("ok")), "final_ok": status == "ok", "latency": first.get("latency"),
            "error": detail if status == "unavailable" else "", "why": detail if status == "invalid" else ""}

base = ARGS["base"]
key = os.environ.get(ARGS["key_env"], "") if ARGS["key_env"] else "unused"
for model in ARGS["models"]:
    res = []
    for d, facts in ARGS["facts"]:
        res.append(run_one(facts, make_asker(model, base, key, ARGS["extra"])))
        time.sleep(ARGS["pause"])
    lat = [r["latency"] for r in res if r["latency"] is not None and not r["error"]]
    k = len(res) or 1
    s = {"runs": len(res), "first_try_pass": round(sum(r["first_ok"] for r in res) / k, 2),
         "final_pass": round(sum(r["final_ok"] for r in res) / k, 2), "errors": sum(bool(r["error"]) for r in res),
         "median_latency_s": round(statistics.median(lat), 1) if lat else None,
         "max_latency_s": round(max(lat), 1) if lat else None,
         "sample_error": next((r["error"][:120] for r in res if r["error"]), ""),
         "sample_invalid": next((r["why"][:120] for r in res if r["why"]), "")}
    print("SCORE-JSON " + json.dumps({"model": model, **s}), flush=True)
"""


def payload(code, args, stub=False):
    files = {k: v.read_text() for k, v in SOURCES.items()}
    return json.dumps({"files": files, "order": ["factcheck", "narrative"], "code": code, "args": args,
                       "stub_psycopg": stub})


def run(cmd, data, tag):
    p = subprocess.run(cmd, input=data, capture_output=True, text=True, env={**os.environ, "KUBECONFIG": KUBECONFIG})
    lines = [l[len(tag) + 1:] for l in p.stdout.splitlines() if l.startswith(tag + " ")]
    if p.returncode or not lines:
        sys.exit(f"{' '.join(cmd[:6])} failed ({p.returncode}): {p.stderr[-600:]}")
    return [json.loads(l) for l in lines]


def score(cmd, models, facts, base, key_env, extra, pause, stub, label):
    print(f"--- {label}: {', '.join(models)}", flush=True)
    args = {"models": models, "facts": facts, "base": base, "key_env": key_env, "extra": extra, "pause": pause}
    out = run(cmd, payload(SCORE_DRIVER, args, stub=stub), "SCORE-JSON")
    for s in out:
        s["where"] = label
        print(f"  {s['model']:28s} first {s['first_try_pass']:.2f}  final {s['final_pass']:.2f}  "
              f"median {s['median_latency_s']}s  max {s['max_latency_s']}s  errors {s['errors']}"
              + (f"  [{s['sample_error'] or s['sample_invalid']}]" if s['errors'] or s['final_pass'] < 1 else ""),
              flush=True)
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--days", type=int, default=10)
    ap.add_argument("--pause", type=float, default=3)
    ap.add_argument("--cloud", default="fast-json,fast-json.2,fast-json.3,general,general.2,reasoning")
    ap.add_argument("--local", default="qwen3.8-27b,gemma4:e4b-it-q8_0")
    ap.add_argument("--ollama", default="http://127.0.0.1:11434/v1")
    ap.add_argument("--call-timeout", type=float, default=120)
    a = ap.parse_args()

    kx = ["kubectl", "-n"]
    facts = run(kx + ["market-data", "exec", "-i", "deploy/telegram-bot", "--", "python", "-c", BOOT],
                payload(FACTS_DRIVER, {"days": a.days}), "FACTS-JSON")[0]
    print(f"facts: {len(facts)} trading days, {facts[-1][0]} .. {facts[0][0]}", flush=True)

    results = []
    # One exec per model so results stream. Per-call cap = --call-timeout with no gateway retries: a model that
    # cannot answer marketdata's call in time is an error for this task (narrative.py's own client timeout is 180 s).
    for m in [x for x in a.local.split(",") if x]:
        results += score([sys.executable, "-I", "-c", BOOT], [m], facts, a.ollama, None,
                         {}, 0.5, True, "local (ollama direct)")
    import yaml   # rpm-aware pause: narrate() makes up to 2 calls/day, so stay under the group's own rpm or the
    rpm = {m["model_name"]: m["litellm_params"].get("rpm") for m in   # gateway skips it ("No deployments available")
           yaml.safe_load((Path(__file__).resolve().parents[1] / "config" / "litellm.yaml").read_text())["model_list"]}
    for m in [x for x in a.cloud.split(",") if x]:
        pause = max(a.pause, 2 * 60 / rpm[m] + 1) if rpm.get(m) else a.pause
        results += score(kx + ["llm", "exec", "-i", "deploy/llm-gateway", "--", "python", "-c", BOOT],
                         [m], facts, "http://127.0.0.1:4000/v1", "LITELLM_MASTER_KEY",
                         {"disable_fallbacks": True, "num_retries": 0, "timeout": a.call_timeout}, pause, True,
                         "cloud (gateway)")

    ranked = sorted(results, key=lambda s: (-s["first_try_pass"], -s["final_pass"], s["median_latency_s"] or 1e9))
    print("RANKING: " + " > ".join(s["model"] for s in ranked))
    print("BAKEOFF-JSON " + json.dumps({"days": [d for d, _ in facts], "results": results}))


if __name__ == "__main__":
    main()
