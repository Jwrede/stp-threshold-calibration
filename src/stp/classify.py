"""The router under test: one `claude -p` call per message, structured answer (process, confidence)."""

from __future__ import annotations

import json
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from .llm import LLM

ROOT = Path(__file__).resolve().parents[2]

# Configurations that were recorded. Haiku runs three times per message (self-consistency),
# Sonnet once. effort None means the Claude Code default for that model.
RUNS = {"haiku": {"model": "haiku", "effort": None, "reps": 3},
        "sonnet": {"model": "sonnet", "effort": "low", "reps": 1}}


def processes() -> list[str]:
    return json.loads((ROOT / "data/processes.json").read_text())["known"]


def items() -> list[dict]:
    return [json.loads(line) for line in (ROOT / "data/items.jsonl").read_text().splitlines()]


def system_prompt(procs: list[str]) -> str:
    lines = "\n".join(f"- {p}" for p in procs)
    return (
        "You route customer messages from a retail bank's app to the back-office process that handles them.\n"
        "Pick exactly one process id from this list:\n"
        f"{lines}\n"
        "- other: the message does not belong to any process above, for example it is about a product or "
        "service that is not listed. These go to a person.\n\n"
        "Also say how confident you are:\n"
        "- high: the message clearly belongs to this process and to no other.\n"
        "- medium: this process is the most likely one, but another listed process could also fit.\n"
        "- low: you are guessing.\n"
        "Answer only with the structured output."
    )


def schema(procs: list[str]) -> dict:
    return {"type": "object", "additionalProperties": False,
            "required": ["process", "confidence"],
            "properties": {"process": {"type": "string", "enum": procs + ["other"]},
                           "confidence": {"type": "string", "enum": ["high", "medium", "low"]}}}


def user_prompt(text: str) -> str:
    return f"Customer message:\n{text}"


def classify_all(run: str, mode: str = "replay", workers: int = 12) -> dict[str, list[dict]]:
    """Return {item id: [recording per repetition]} for one configuration."""
    cfg = RUNS[run]
    procs = processes()
    sysp, sch = system_prompt(procs), schema(procs)
    llm = LLM(cfg["model"], ROOT / "recordings", mode=mode, effort=cfg["effort"], max_budget_usd=0.20)
    jobs = [(it, r) for it in items() for r in range(cfg["reps"])]

    def one(job):
        it, r = job
        return it["id"], r, llm.complete(sysp, sch, user_prompt(it["text"]), rep=r)

    out: dict[str, list[dict]] = {}
    with ThreadPoolExecutor(max_workers=workers if mode == "record" else 4) as ex:
        for iid, r, rec in ex.map(one, jobs):
            out.setdefault(iid, [None] * cfg["reps"])[r] = rec
    return out
