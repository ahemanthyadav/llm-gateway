#!/usr/bin/env python3
"""model-watch — daily retirement watch for the gateway's cloud models (pending D8, 2026-11-12).

Why: four NVIDIA models were retired / became 404 within ~2 weeks (Oct–Nov 2026) and nobody noticed, because the
fallback chains hid it (`reasoning` silently fell through to `general`). This calls EVERY active cloud group
directly with fallbacks disabled, so a dead model shows up as a failure instead of being masked.

Active group = a public capability or a member of a fallback chain. Skipped: local (gw_local, workstation may be
off; `private` fails closed by design), router/selftest groups, and the parked non-NVIDIA entries that are in no
chain. On any FAIL, EMPTY reply, or SLOW > SLOW_S it sends one Telegram message to the owner; all-OK sends nothing.

Runs as CronJob llm/model-watch (manifests/model-watch.yaml; install with ops/model-watch.sh install).
Env: GATEWAY_URL, LITELLM_MASTER_KEY, CONFIG (path to litellm.yaml), SLOW_S (default 30), REASONING_SLOW_S (default 60),
     TELEGRAM_BOT_TOKEN, TELEGRAM_CHAT_ID (Telegram vars optional: without them it only prints). Exit 1 if anything failed.
"""
import json, os, sys, time, urllib.error, urllib.parse, urllib.request

import yaml

GATEWAY = os.environ.get("GATEWAY_URL", "http://llm-gateway.llm.svc.cluster.local:4000").rstrip("/")
MASTER = os.environ["LITELLM_MASTER_KEY"]
CFG = yaml.safe_load(open(os.environ.get("CONFIG", "/app/config/litellm.yaml")))
SLOW_S = float(os.environ.get("SLOW_S", "30"))
REASONING_SLOW_S = float(os.environ.get("REASONING_SLOW_S", "60"))
PUBLIC = {"fast-json", "general", "reasoning", "long-context", "embed"}


def active_groups():
    in_chain = set()
    for d in CFG["litellm_settings"]["fallbacks"]:
        for src, targets in d.items():
            in_chain.add(src)
            in_chain.update(targets)
    out = {}
    for m in CFG["model_list"]:
        name, info = m["model_name"], m.get("model_info", {})
        if info.get("gw_local") or info.get("gw_provider") in (None, "none") or name.startswith("selftest"):
            continue
        if name in PUBLIC or name in in_chain:
            out.setdefault(name, (m["litellm_params"]["model"], info.get("mode") == "embedding"))
    return out


def call(group, embed):
    if embed:
        path, body = "/v1/embeddings", {"model": group, "input": ["ping"]}
    else:
        # max_tokens 400: enough for a non-thinking answer; a model that silently spends it on reasoning returns
        # EMPTY content with HTTP 200 (mistral-large-4, 2026-11-12) — that is reported as EMPTY, not OK.
        path, body = "/v1/chat/completions", {"model": group, "max_tokens": 400,
                                              "messages": [{"role": "user", "content": "Reply with exactly: OK"}]}
    body.update({"disable_fallbacks": True, "num_retries": 0})
    req = urllib.request.Request(GATEWAY + path, data=json.dumps(body).encode(),
                                 headers={"Authorization": "Bearer " + MASTER, "Content-Type": "application/json"})
    t = time.time()
    try:
        with urllib.request.urlopen(req, timeout=200) as r:
            data = json.load(r)
            if not embed and not (data["choices"][0]["message"].get("content") or "").strip():
                return -1, "EMPTY content (thinking used the token budget?)", time.time() - t
            return r.status, "", time.time() - t
    except urllib.error.HTTPError as e:
        return e.code, (e.read() or b"").decode(errors="replace")[:140].replace("\n", " "), time.time() - t
    except Exception as e:
        return 0, f"{type(e).__name__}: {e}"[:140], time.time() - t


def telegram(text):
    token, chat = os.environ.get("TELEGRAM_BOT_TOKEN"), os.environ.get("TELEGRAM_CHAT_ID")
    if not (token and chat):
        print("(no Telegram credentials — alert printed only)")
        return
    data = urllib.parse.urlencode({"chat_id": chat, "text": text, "disable_web_page_preview": "true"}).encode()
    try:
        urllib.request.urlopen(f"https://api.telegram.org/bot{token}/sendMessage", data=data, timeout=30).read()
        print("alert sent to Telegram")
    except Exception as e:
        print(f"Telegram send failed: {type(e).__name__}")


def main():
    problems = []
    for group, (model, embed) in sorted(active_groups().items()):
        status, err, secs = call(group, embed)
        slow_s = REASONING_SLOW_S if (group == "reasoning" or group.startswith("reasoning.")) else SLOW_S
        if status == -1:
            line = f"EMPTY {group} ({model}) {err}"
            problems.append(line)
        elif status != 200:
            line = f"FAIL {group} ({model}) HTTP {status} {err}"
            problems.append(line)
        elif secs > slow_s:
            line = f"SLOW {group} ({model}) {secs:.0f}s (>{slow_s:.0f}s)"
            problems.append(line)
        else:
            line = f"OK   {group} ({model}) {secs:.1f}s"
        print(line, flush=True)
        time.sleep(3)   # NVIDIA free tier is ~40 rpm per account, shared with marketdata
    if problems:
        telegram("llm-gateway model watch: " + str(len(problems)) + " problem(s)\n" + "\n".join(problems)
                 + "\nNext: ops/probe-models.sh, replace in config/litellm.yaml (ADR 0002).")
        print("MODEL-WATCH-FAIL")
        return 1
    print("MODEL-WATCH-OK")
    return 0


if __name__ == "__main__":
    sys.exit(main())
