"""Phase 15.3 follow-up benchmark (see namma_agent/core/carry_eval.py).

    python scripts/carry_benchmark.py          # offline, no API key, about 10 s

Turn 1 reads a seeded 9-file project; turn 2 asks about three of the files. It
prints, for each scripted brain with carried tool results off and on: model calls,
read_file calls, file characters sent again, raw input tokens and a cache-aware
billed estimate. Results are recorded in docs/BENCHMARKS.md.
"""
from __future__ import annotations

import logging
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from namma_agent.core.carry_eval import format_report, run_all  # noqa: E402

if __name__ == "__main__":
    logging.disable(logging.INFO)
    print(format_report(run_all()))
