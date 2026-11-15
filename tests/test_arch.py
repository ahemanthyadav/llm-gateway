#!/usr/bin/env python3
"""Unit tests for llm-gateway arch/ modules and config generator."""

import os
import sys
import tempfile
import unittest
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from arch.budget_enforcer import BudgetEnforcer, BudgetExceededError  # noqa: E402
from arch.capability_router import CapabilityRouter  # noqa: E402
from arch.fallback_diversification import validate_cross_family_diversification  # noqa: E402
from arch.litellm_config import generate_reference_config  # noqa: E402
from arch.project_key import (  # noqa: E402
    KeyScoper,
    ProjectKeyConfig,
    deploy_project_key,
    generate_project_key,
)
from arch.rpm_budget import (  # noqa: E402
    NVIDIA_FREE_TIER_RPM_BUDGET,
    PerKeyBudget,
    PerKeyRateLimiter,
    RpmBudgetTracker,
)


class TestCapabilityRouterAndDiversification(unittest.TestCase):
    def setUp(self):
        self.cfg_path = str(ROOT / "config" / "litellm.yaml")
        self.router = CapabilityRouter(self.cfg_path)

    def test_public_capabilities_loaded(self):
        caps = set(self.router.all_capabilities())
        for expected in ("fast-json", "general", "reasoning", "long-context", "embed"):
            self.assertIn(expected, caps)

    def test_cross_family_diversification(self):
        families_by_cap = validate_cross_family_diversification(self.router)
        for cap, fams in families_by_cap.items():
            self.assertGreaterEqual(len(fams), 2, f"{cap} lacks cross-family failover")


class TestRpmAndBudgetEnforcement(unittest.TestCase):
    def test_rpm_budget_tracker(self):
        tracker = RpmBudgetTracker(str(ROOT / "config" / "litellm.yaml"))
        ok, msg = tracker.check_budget()
        self.assertTrue(ok, msg)
        self.assertLessEqual(tracker.total_rpm, NVIDIA_FREE_TIER_RPM_BUDGET)
        self.assertGreaterEqual(tracker.rpm_headroom(), 0)
        self.assertIn("fast-json", tracker.deployment_rpm)

    def test_per_key_rate_limiter(self):
        limiter = PerKeyRateLimiter(rpm_limit=2)
        ok1, w1 = limiter.try_consume("proj-a")
        ok2, w2 = limiter.try_consume("proj-a")
        ok3, w3 = limiter.try_consume("proj-a")
        self.assertTrue(ok1)
        self.assertTrue(ok2)
        self.assertFalse(ok3)
        self.assertGreater(w3, 0.0)
        limiter.reset_key("proj-a")
        ok4, _ = limiter.try_consume("proj-a")
        self.assertTrue(ok4)

    def test_budget_enforcer_and_per_key_budget(self):
        enforcer = BudgetEnforcer(key_alias="marketdata", max_budget_usd=1.00)
        self.assertTrue(enforcer.can_proceed(0.40))
        enforcer.record_actual_spend("fast-json", 0.40)
        self.assertAlmostEqual(enforcer.spent_usd, 0.40)
        self.assertAlmostEqual(enforcer.remaining_usd, 0.60)

        # Next request of $0.70 would exceed $1.00 budget
        self.assertFalse(enforcer.can_proceed(0.70))
        with self.assertRaises(BudgetExceededError):
            enforcer.require_proceed(0.70)

        stats = enforcer.stats()
        self.assertEqual(stats["enforced_count"], 1)
        self.assertEqual(stats["blocked_count"], 2)


class TestProjectKeyScoping(unittest.TestCase):
    def setUp(self):
        self.router = CapabilityRouter(str(ROOT / "config" / "litellm.yaml"))

    def test_valid_key_with_positive_budget_and_expanded_models(self):
        cfg = ProjectKeyConfig(
            key_alias="marketdata",
            api_key=generate_project_key(),
            base_url="http://llm-gateway.llm.svc.cluster.local:4000/v1",
            capabilities=["fast-json", "embed"],
            rpm_limit=10,
            max_budget_usd=25.0,
            budget_duration="30d",
            metadata={"project": "marketdata"},
        )
        scoper = KeyScoper(self.router, cfg)
        self.assertTrue(scoper.is_valid(), scoper.errors)
        expanded = scoper.expanded_models()
        self.assertEqual(
            expanded,
            ["fast-json", "fast-json.2", "fast-json.3", "embed", "embed.2"],
        )
        deployed = deploy_project_key(cfg, self.router)
        self.assertEqual(deployed["models"], expanded)

    def test_invalid_capability_and_duration_detected(self):
        cfg = ProjectKeyConfig(
            key_alias="bad",
            api_key=generate_project_key(),
            base_url="http://llm-gateway.llm.svc.cluster.local:4000/v1",
            capabilities=["fast-json", "unknown-cap"],
            rpm_limit=0,
            max_budget_usd=10.0,
            budget_duration="invalid",
            metadata={},
        )
        scoper = KeyScoper(self.router, cfg)
        self.assertFalse(scoper.is_valid())
        self.assertEqual(len(scoper.errors), 3)


class TestLitellmConfigGenerator(unittest.TestCase):
    def test_generated_reference_config_is_valid(self):
        old_cwd = os.getcwd()
        os.chdir(ROOT)
        try:
            with tempfile.NamedTemporaryFile(suffix=".yaml", delete=False) as tf:
                tmp_path = tf.name
            try:
                generate_reference_config(tmp_path)
                cfg = yaml.safe_load(Path(tmp_path).read_text())
                self.assertIn("model_list", cfg)
                self.assertIn("litellm_settings", cfg)
                # Ensure every model entry has litellm_params and model_info
                for m in cfg["model_list"]:
                    self.assertIn("litellm_params", m)
                    self.assertIn("model", m["litellm_params"])
                    self.assertIn("model_info", m)
                # Ensure CapabilityRouter can parse generated config and validate chains
                router = CapabilityRouter(tmp_path)
                self.assertTrue(
                    {"fast-json", "general", "reasoning", "long-context", "embed", "selftest"}
                    <= set(router.all_capabilities())
                )
            finally:
                if os.path.exists(tmp_path):
                    os.unlink(tmp_path)
        finally:
            os.chdir(old_cwd)


if __name__ == "__main__":
    unittest.main()
