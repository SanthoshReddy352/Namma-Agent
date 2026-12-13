"""Follow-up benchmark for Phase 15.3: does turn 2 reuse what turn 1 read?

A seeded fixture project, the real agent loop, the real file tools and a scripted
brain. Turn 1 lists the project and reads every file. Turn 2 asks about three of
them. Two brains:

- ``rational`` reads a file only if its content is not already in its messages,
  the way a careful model does;
- ``eager`` always reads the three files it needs again;
- ``eager_all`` reads every file again, which is what the owner saw (2026-12-12).

Each runs with carried tool results off (the old behaviour) and on. Measured on
turn 2: model calls, read_file calls, characters of file content sent again, and
the input size of every model call (about 4 characters per token), and a billed
estimate that counts the prompt prefix repeated from the previous call at 10% of the
input price, the way provider prompt caching does. No API key, no
network. Runner: ``scripts/carry_benchmark.py``. Results: ``docs/BENCHMARKS.md``.
"""
from __future__ import annotations

import tempfile
from pathlib import Path
from typing import Optional

from namma_agent.core.providers.base import LLMResponse, Provider, ToolCall

#: The fixture: eight modules of a small shop app, each a few KB of real-looking code.
_MODULES = {
    "models.py": "Item, Customer and Order dataclasses with validation helpers",
    "pricing.py": "price rules: bulk discounts, coupons, tax by region",
    "inventory.py": "stock levels, reservations and reorder thresholds",
    "orders.py": "order lifecycle: create, pay, ship, cancel, refund",
    "payments.py": "payment provider adapter with retries and idempotency keys",
    "shipping.py": "carrier quotes, label creation and tracking updates",
    "notifications.py": "email and SMS templates for order events",
    "reports.py": "daily sales and stock reports",
}
FOLLOW_UP_FILES = ("orders.py", "payments.py", "pricing.py")


def seed_project(root: Path) -> Path:
    proj = root / "shop"
    proj.mkdir(parents=True, exist_ok=True)
    (proj / "README.md").write_text("# shop\nA small order-management service.\n",
                                    encoding="utf-8")
    for name, purpose in _MODULES.items():
        stem = name[:-3]
        body = [f'"""{stem}: {purpose}."""', "from __future__ import annotations", ""]
        for i in range(24):
            body += [f"def {stem}_step_{i}(value: int, rate: float = 0.{i + 1}) -> float:",
                     f'    """Step {i} of {stem}: {purpose} (rule {i})."""',
                     f"    adjusted = value * (1 + rate) - {i}",
                     f"    return round(adjusted if adjusted > {i * 3} else {i * 3}, 2)", ""]
        (proj / name).write_text("\n".join(body), encoding="utf-8")
    return proj


def _in_messages(messages: list, text: str) -> bool:
    return any(text in str(m.get("content") or "") for m in messages)


class ScriptedReader(Provider):
    """The scripted brain. ``policy`` is 'rational' or 'eager'."""

    name = "scripted-reader"

    def __init__(self, proj: Path, policy: str):
        super().__init__(model="scripted-reader")
        self.proj, self.policy = proj, policy
        self.turn = 0
        self.calls: list[dict] = []   # per model call: turn, input chars
        self._stage = 0

    def is_available(self):
        return True

    def start_turn(self, n: int) -> None:
        self.turn, self._stage = n, 0

    def generate(self, messages, tools=None, stream=False, on_token=None, on_thinking=None):
        flat = "".join(f"{m.get('role')}:{m.get('content') or ''}" for m in messages)
        size = sum(len(str(m.get("content") or "")) for m in messages)
        prev = getattr(self, "_prev_flat", "")
        common = 0
        for a, b in zip(prev, flat):
            if a != b:
                break
            common += 1
        self._prev_flat = flat
        cached = min(common, size)
        self.calls.append({"turn": self.turn, "input_chars": size,
                           "billed_chars": (size - cached) + cached * 0.1})
        if self.turn == 2:   # file content sent back by this turn's own reads
            self.resent = max(getattr(self, "resent", 0), sum(
                len(str(m.get("content") or "")) for m in messages
                if m.get("role") == "tool" and str(m.get("tool_call_id", "")).startswith("f")))
        usage = {"input_tokens": size // 4, "output_tokens": 50}
        self._stage += 1
        files = sorted(p for p in self.proj.iterdir() if p.is_file())
        if self.turn == 1:
            if self._stage == 1:
                return LLMResponse(content="", usage=usage, tool_calls=[
                    ToolCall(id="l1", name="list_dir", args={"path": str(self.proj)})])
            if self._stage == 2:
                return LLMResponse(content="", usage=usage, tool_calls=[
                    ToolCall(id=f"r{i}", name="read_file", args={"path": str(p)})
                    for i, p in enumerate(files)])
            return LLMResponse(content="It is an order service: models, pricing, stock, "
                               "orders, payments, shipping, notifications and reports.",
                               usage=usage)
        if self._stage == 1:
            wanted = ([p for p in files] if self.policy == "eager_all"
                      else [self.proj / f for f in FOLLOW_UP_FILES])
            if self.policy == "rational":
                wanted = [p for p in wanted
                          if not _in_messages(messages, p.read_text(encoding="utf-8")[:2000])]
            if wanted:
                return LLMResponse(content="", usage=usage, tool_calls=[
                    ToolCall(id=f"f{i}", name="read_file", args={"path": str(p)})
                    for i, p in enumerate(wanted)])
        return LLMResponse(content="Orders call payments with an idempotency key, and "
                           "pricing runs before payment.", usage=usage)


def _registry():
    from namma_agent.core.tools import ToolRegistry
    from namma_agent.tools import file_ops
    reg = ToolRegistry()
    file_ops.register(reg)
    return reg


def run_case(policy: str, carry: bool, root: Optional[Path] = None) -> dict:
    """One brain, carry off or on. Returns the turn-2 numbers."""
    from namma_agent.core.agent import DEFAULT_CARRY_FRACTION, Agent
    from namma_agent.core.memory import Database
    from namma_agent.core.persona import load_persona

    def go(base: Path) -> dict:
        proj = seed_project(base)
        brain = ScriptedReader(proj, policy)
        agent = Agent(brain, _registry(), Database(":memory:"), load_persona())
        agent.carry_fraction = DEFAULT_CARRY_FRACTION if carry else 0.0
        brain.start_turn(1)
        first = agent.process_turn(f"Read the project in {proj} and understand it.",
                                   mode="agent")
        brain.start_turn(2)
        second = agent.process_turn("How do orders, payments and pricing work together?",
                                    session_id=first.session_id, mode="agent")
        reads = sum(1 for st in second.steps or []
                    if st.get("kind") == "tool" and st.get("tool") == "read_file")
        turn2 = [c for c in brain.calls if c["turn"] == 2]
        chars = sum(c["input_chars"] for c in turn2)
        billed = sum(c["billed_chars"] for c in turn2)
        return {"policy": policy, "carry": carry, "calls": len(turn2), "read_calls": reads,
                "input_chars": chars, "input_tokens": chars // 4,
                "billed_tokens": int(billed // 4),
                "resent_chars": getattr(brain, "resent", 0)}
    if root is not None:
        return go(root)
    with tempfile.TemporaryDirectory(prefix="namma-carry-eval-") as tmp:
        return go(Path(tmp))


def run_all() -> list[dict]:
    return [run_case(p, c) for p in ("rational", "eager", "eager_all") for c in (False, True)]


def format_report(rows: list[dict]) -> str:
    out = ["brain      carry  model calls  read_file calls  file chars re-sent  input tokens"
           "  billed (cache-aware)"]
    for r in rows:
        out.append(f"{r['policy']:<10} {'on ' if r['carry'] else 'off'}    {r['calls']:>7}"
                   f"  {r['read_calls']:>15}  {r['resent_chars']:>18,}  {r['input_tokens']:>12,}"
                   f"  {r['billed_tokens']:>20,}")
    return "\n".join(out)


