"""Langfuse tracing helpers for llm-gateway.

Credentials (loaded lazily at first use, never committed):

    1. Per-project .env file (gitignored) — primary source
    2. ~/.secrets.ai — fallback source

    LANGFUSE_PUBLIC_KEY   pk-lf-...   from Langfuse project Settings > API Keys
    LANGFUSE_SECRET_KEY   sk-lf-...   from Langfuse project Settings > API Keys
    LANGFUSE_BASE_URL     https://us.cloud.langfuse.com

In the LiteLLM container, credentials come from Secret `llm/llm-gateway`
(`langfuse-public-key`, `langfuse-secret-key` in manifests/gateway.yaml).
For local ops scripts, create a gitignored .env file.

Note (ADR 0003): Never trace `private` capability prompts or responses to
Langfuse Cloud. The proxy enforces `turn_off_message_logging: true` in
config/litellm.yaml so message payloads never leave the cluster.

Best practices (Langfuse instrumentation guide):
- Langfuse client initialized lazily after env vars are loaded.
- Every LLM-related operation is a `generation` or `span` observation.
- `session_id` groups operations by capability for the Sessions view.
- Metadata carries capability/model info for dashboard filtering.
- No sensitive data (API keys, provider keys) is traced.
- `flush()` is called before process exit in short-lived ops scripts.
"""
from __future__ import annotations

import os
import pathlib
from contextlib import contextmanager
from functools import wraps
from typing import Callable, Optional

from langfuse import Langfuse, observe  # noqa: E402  (lazy init below)
from langfuse.types import TraceContext

_langfuse: Optional[Langfuse] = None


def _load_env() -> None:
    """Load Langfuse credentials from per-project .env, falling back to ~/.secrets.ai.

    .env is the primary source (gitignored, never committed). ~/.secrets.ai is
    the workstation-wide fallback. Existing environment variables are never
    overwritten. In Kubernetes, the langfuse-keys Secret injects the vars
    directly, so this function is a no-op there (vars already set).
    """
    here = pathlib.Path(__file__).resolve()
    for d in [here.parent] + list(here.parents):
        env_file = d / ".env"
        if env_file.is_file():
            _dotenv_load(env_file)
            return
    secrets_ai = pathlib.Path.home() / ".secrets.ai"
    if secrets_ai.is_file():
        _dotenv_load(secrets_ai)


def _dotenv_load(path: pathlib.Path) -> None:
    """Parse a simple KEY=VALUE file (no shell expansion, no export prefix).

    Lines starting with # are comments. Blank lines are skipped. Values may be
    quoted with single or double quotes. Existing env vars are preserved.
    """
    for raw in path.read_text().splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if "=" not in line:
            continue
        key, _, value = line.partition("=")
        key = key.strip()
        value = value.strip().strip('"').strip("'")
        if key and key not in os.environ:
            os.environ[key] = value


def _get_langfuse() -> Langfuse:
    """Lazy singleton: load creds then create the Langfuse client."""
    global _langfuse
    if _langfuse is None:
        _load_env()
        _langfuse = Langfuse()
    return _langfuse


def flush() -> None:
    """Flush pending traces to Langfuse. Call before process exit."""
    _get_langfuse().flush()


@observe(name="llm-gateway.completion", as_type="generation", capture_input=True, capture_output=True)
def traced_completion(
    messages: list[dict],
    model: str,
    capability: str,
    max_tokens: int = 4096,
    temperature: float = 0.2,
    metadata: Optional[dict] = None,
) -> dict:
    """Record an LLM completion as a Langfuse generation observation."""
    return {
        "model": model,
        "messages": messages,
        "max_tokens": max_tokens,
        "temperature": temperature,
        "capability": capability,
        "_metadata": metadata or {},
    }


@contextmanager
def start_run_trace(operation: str, capability: str, run_id: str):
    """Open the root span for a Langfuse trace.

    Use as:

        with start_run_trace("bakeoff", "fast-json", "2026-12-21"):
            ... run the operation ...

    All @observe observations inside this block nest under this trace.
    """
    lf = _get_langfuse()
    trace_id = lf.create_trace_id(seed=run_id)
    trace_context = TraceContext(trace_id=trace_id)
    with lf.start_as_current_observation(
        trace_context=trace_context,
        name=f"llm-gateway:{operation}",
        as_type="span",
        metadata={
            "feature": "llm-gateway",
            "operation": operation,
            "capability": capability,
            "run_id": run_id,
        },
        tags=["llm-gateway", "proxy", operation, capability],
    ):
        yield


def observe_completion(func: Callable) -> Callable:
    """Decorate an LLM-calling function (returns (text, model)) so its
    generation is traced."""
    @wraps(func)
    @observe(name=f"llm-gateway.{func.__name__}", as_type="generation", capture_input=True, capture_output=True)
    def wrapper(*args, **kwargs):
        text, model = func(*args, **kwargs)
        return {"text": text, "model": model}
    return wrapper
