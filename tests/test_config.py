#!/usr/bin/env python3
"""Guards for config/litellm.yaml — the rules that make the gateway safe to share.

    python3 tests/test_config.py
"""
import re
import unittest
from collections import defaultdict
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
CFG = yaml.safe_load((ROOT / "config" / "litellm.yaml").read_text())
CAPABILITIES = {"fast-json", "general", "reasoning", "long-context", "embed", "private"}   # public contract
NVIDIA_RPM_BUDGET = 30          # of the ~40/min free-tier account limit (headroom)


def groups():
    g = defaultdict(list)
    for m in CFG["model_list"]:
        g[m["model_name"]].append(m)
    return g


def chain(cap):
    fb = {k: v for d in CFG["litellm_settings"]["fallbacks"] for k, v in d.items()}
    return [cap] + fb.get(cap, [])


class Config(unittest.TestCase):
    def test_public_capabilities_exist(self):
        self.assertTrue(CAPABILITIES <= set(groups()))

    def test_every_fallback_target_is_defined(self):
        g = groups()
        for d in CFG["litellm_settings"]["fallbacks"]:
            for src, targets in d.items():
                self.assertIn(src, g)
                for t in targets:
                    self.assertIn(t, g, f"fallback {src} -> {t} undefined")

    def test_each_capability_has_failover_across_families(self):
        g = groups()
        for cap in CAPABILITIES:
            # embed uses a single model (ollama/embeddinggemma:300m) to keep a consistent
            # 768-dim vector space for RAG. Adding models from other families would break
            # vector compatibility between fallback candidates.
            if cap == "embed":
                continue
            fams = {m["model_info"]["gw_family"] for name in chain(cap) for m in g[name]}
            self.assertGreaterEqual(len(chain(cap)), 2, f"{cap}: no fallback")
            self.assertGreaterEqual(len(fams), 2, f"{cap}: all fallbacks in one model family")

    def test_no_self_referential_fallbacks(self):
        for d in CFG["litellm_settings"]["fallbacks"]:
            for src, targets in d.items():
                self.assertNotIn(src, targets, f"{src}: self-referential fallback loop")

    def test_no_hardcoded_ips_in_config(self):
        raw = (ROOT / "config" / "litellm.yaml").read_text(encoding="utf-8")
        # Rule 1: no private LAN IPs in tracked files (loopback 127.0.0.1 for selftest is fine)
        self.assertIsNone(
            re.search(r"\b(?:10\.\d+\.\d+\.\d+|192\.168\.\d+\.\d+|172\.(?:1[6-9]|2\d|3[01])\.\d+\.\d+)\b", raw),
            "config/litellm.yaml contains a hardcoded private IP (Rule 1)",
        )

    def test_private_content_not_logged_to_cloud_callbacks(self):
        """ADR 0003: if cloud tracing callbacks (e.g. langfuse) are enabled globally while `private`
        is served by the same proxy, message payloads MUST NOT be logged."""
        ls = CFG["litellm_settings"]
        cbs = set(ls.get("success_callback", []) or []) | set(ls.get("failure_callback", []) or [])
        cloud_tracers = cbs - {"prometheus"}
        if cloud_tracers:
            self.assertTrue(
                ls.get("turn_off_message_logging"),
                f"cloud callbacks {cloud_tracers} enabled without turn_off_message_logging: true (ADR 0003)",
            )

    def test_prometheus_records_both_success_and_failure(self):
        ls = CFG["litellm_settings"]
        self.assertIn("prometheus", ls.get("success_callback", []) or [])
        self.assertIn("prometheus", ls.get("failure_callback", []) or [])

    def test_env_refs_are_wired_in_gateway_manifest(self):
        """Every os.environ/VAR referenced in config/litellm.yaml must be wired in manifests/gateway.yaml."""
        raw = (ROOT / "config" / "litellm.yaml").read_text(encoding="utf-8")
        # Parse structured YAML values (not comments) for os.environ/VAR references
        referenced = set()

        def walk(obj):
            if isinstance(obj, dict):
                for v in obj.values():
                    walk(v)
            elif isinstance(obj, list):
                for v in obj:
                    walk(v)
            elif isinstance(obj, str) and obj.startswith("os.environ/"):
                referenced.add(obj.split("/", 1)[1])

        walk(CFG)
        docs = list(yaml.safe_load_all((ROOT / "manifests" / "gateway.yaml").read_text(encoding="utf-8")))
        dep = next(d for d in docs if d and d.get("kind") == "Deployment")
        wired = {e["name"] for e in dep["spec"]["template"]["spec"]["containers"][0]["env"]}
        missing = referenced - wired
        self.assertEqual(missing, set(), f"env vars referenced in litellm.yaml missing from gateway.yaml: {missing}")

    def test_secrets_are_env_references_only(self):
        for m in CFG["model_list"]:
            key = m["litellm_params"].get("api_key")
            if key and m["model_info"].get("gw_cost") != "test":
                self.assertTrue(str(key).startswith("os.environ/"), f"{m['model_name']}: literal api_key")
        for k in ("master_key", "database_url"):
            self.assertTrue(CFG["general_settings"][k].startswith("os.environ/"))

    def test_nvidia_rpm_fits_the_free_tier(self):
        total = 0
        for m in CFG["model_list"]:
            if m["litellm_params"]["model"].startswith("nvidia_nim/"):
                self.assertIn("rpm", m["litellm_params"], f"{m['model_name']}: NVIDIA deployment without rpm")
                total += m["litellm_params"]["rpm"]
        self.assertLessEqual(total, NVIDIA_RPM_BUDGET)

    def test_model_ids_are_pinned_not_aliases(self):
        for m in CFG["model_list"]:
            self.assertFalse(re.search(r"latest|~", m["litellm_params"]["model"]), m["model_name"])

    def test_routing_lives_in_git(self):
        self.assertFalse(CFG["general_settings"]["store_model_in_db"])

    def test_private_chain_never_leaves_the_workstation(self):
        """ADR 0003: sensitive data must fail closed, never fall back to a cloud provider."""
        g = groups()
        for name in chain("private"):
            for m in g[name]:
                self.assertEqual(m["model_info"]["gw_provider"], "ollama", f"{name}: cloud model in private chain")
                self.assertTrue(m["model_info"].get("gw_local"), name)

    def test_cloud_chains_put_local_last(self):
        """ADR 0003: free cloud tiers first; the local GPU only as the final backup."""
        g = groups()
        for cap in ("general", "reasoning"):
            local = [i for i, n in enumerate(chain(cap)) if any(m["model_info"].get("gw_local") for m in g[n])]
            self.assertEqual(local, [len(chain(cap)) - 1], f"{cap}: local must be last")

    def test_free_tier_failover_is_fast(self):
        """ADR 0004: proactive rpm routing; a 429 or timeout moves down the chain instead of hammering one provider."""
        rs = CFG["router_settings"]
        self.assertEqual(rs["routing_strategy"], "usage-based-routing-v2")
        self.assertEqual(rs["retry_policy"]["RateLimitErrorRetries"], 0)
        self.assertEqual(rs["retry_policy"]["TimeoutErrorRetries"], 0)
        self.assertLessEqual(rs["cooldown_time"], 120)
        for m in CFG["model_list"]:
            if m["model_info"].get("gw_cost") not in ("test", "router"):   # router = strategy marker, no provider
                self.assertIn("timeout", m["litellm_params"], f"{m['model_name']}: no timeout")

    def test_nvidia_chat_makes_one_attempt_per_call(self):
        """ADR 0004 update 2026-11-26: the nvidia_nim provider drops max_retries unless it is explicitly allowed, and
        the OpenAI client then makes 3 attempts, so a timeout costs 3x `timeout`."""
        for m in CFG["model_list"]:
            p = m["litellm_params"]
            if str(p.get("model", "")).startswith("nvidia_nim/") and m["model_info"].get("mode") != "embedding":
                self.assertEqual(p.get("max_retries"), 0, f"{m['model_name']}: max_retries must be 0")
                self.assertIn("max_retries", p.get("allowed_openai_params", []), f"{m['model_name']}: not allowed")

    def test_auto_routes_only_to_public_cloud_first_capabilities(self):
        """ADR 0005: `auto` forwards to capabilities (keeping their chains) and never to `private`."""
        (auto,) = groups()["auto"]
        tiers = auto["litellm_params"]["complexity_router_config"]["tiers"]
        self.assertEqual(set(tiers), {"SIMPLE", "MEDIUM", "COMPLEX", "REASONING"})
        for tier, target in tiers.items():
            self.assertIn(target, CAPABILITIES - {"private", "embed"}, f"{tier} -> {target}")

    def test_selftest_chain_needs_no_provider(self):
        g = groups()
        self.assertEqual(chain("selftest"), ["selftest", "selftest.2"])
        self.assertIn("mock_response", g["selftest.2"][0]["litellm_params"])


if __name__ == "__main__":
    unittest.main(verbosity=1)
