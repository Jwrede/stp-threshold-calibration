"""`claude -p` with structured output, recorded per call so tests and CI replay without an LLM.

The recording key covers system prompt, JSON schema, model, effort, prompt and repetition number.
Any change to the prompt or the process list therefore needs a new recording.
"""

from __future__ import annotations

import hashlib
import json
import subprocess
import time
from pathlib import Path


class LLMError(Exception):
    pass


def key(system: str, schema: dict, model: str, effort: str | None, prompt: str, rep: int = 0) -> str:
    h = hashlib.sha256()
    for part in (system, json.dumps(schema, sort_keys=True), model, str(effort), prompt, str(rep)):
        h.update(part.encode())
        h.update(b"\0")
    return h.hexdigest()[:16]


class LLM:
    """mode "replay": recordings only, fails if one is missing. mode "record": call when missing."""

    def __init__(self, model: str, recordings: str | Path, mode: str = "replay", effort: str | None = None,
                 timeout: int = 300, max_budget_usd: float = 0.50):
        self.model, self.mode, self.effort = model, mode, effort
        self.timeout, self.max_budget_usd = timeout, max_budget_usd
        self.dir = Path(recordings) / model

    def complete(self, system: str, schema: dict, prompt: str, rep: int = 0) -> dict:
        k = key(system, schema, self.model, self.effort, prompt, rep)
        path = self.dir / f"{k}.json"
        if path.exists():
            return json.loads(path.read_text())
        if self.mode == "replay":
            raise LLMError(f"no recording {path}; run with --mode record")
        rec = self._call(system, schema, prompt)
        rec["key"] = k
        rec["rep"] = rep
        rec["prompt_sha256"] = hashlib.sha256(prompt.encode()).hexdigest()
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(rec, indent=1, ensure_ascii=False) + "\n")
        return rec

    def _call(self, system: str, schema: dict, prompt: str) -> dict:
        cmd = ["claude", "-p", "--model", self.model, "--tools", "", "--strict-mcp-config",
               "--setting-sources", "", "--no-session-persistence", "--system-prompt", system,
               "--output-format", "json", "--json-schema", json.dumps(schema),
               "--max-budget-usd", str(self.max_budget_usd)]
        if self.effort:
            cmd += ["--effort", self.effort]
        t0 = time.monotonic()
        last = ""
        for attempt in range(3):
            try:
                p = subprocess.run(cmd, input=prompt, capture_output=True, text=True, timeout=self.timeout)
            except subprocess.TimeoutExpired:
                last = f"timeout after {self.timeout}s"
                continue
            if p.returncode == 0:
                try:
                    out = json.loads(p.stdout)
                except json.JSONDecodeError:
                    last = "invalid JSON from claude -p"
                    continue
                if out.get("is_error") or out.get("structured_output") is None:
                    last = str(out.get("result") or out.get("subtype"))[:300]
                    continue
                usage = out.get("usage") or {}
                return {"model": self.model, "effort": self.effort,
                        "resolved_models": sorted((out.get("modelUsage") or {}).keys()),
                        "output": out["structured_output"], "cost_usd": out.get("total_cost_usd"),
                        "input_tokens": usage.get("input_tokens"), "output_tokens": usage.get("output_tokens"),
                        "duration_ms": out.get("duration_ms"), "wall_ms": int((time.monotonic() - t0) * 1000),
                        "attempts": attempt + 1}
            last = (p.stderr or p.stdout)[:300]
            time.sleep(2 * (attempt + 1))
        raise LLMError(f"claude -p failed after 3 attempts: {last}")
