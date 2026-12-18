"""Phase 26.0 spike: how long a UI Automation read takes, three ways.

1. today:  core/desktop_control.read_tree — a new PowerShell process per call, walking
           element by element (several cross-process calls per element).
2. worker: the same walk in one PowerShell process kept alive (JSON lines in/out).
3. cached: the kept-alive process with one CacheRequest for the whole subtree
           (Freefall's idea: one cross-process call per read, properties from the cache).

Opens Calculator, Settings and a File Explorer window on an empty scratch folder (harmless,
nothing typed or clicked), reads each a few times, then closes the windows it opened.
    python scripts/doom_spike/bench_uia.py
"""
from __future__ import annotations

import ctypes
import json
import os
import statistics
import subprocess
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from namma_agent.core import desktop_control as dc  # noqa: E402

RUNS = 5

PRELUDE = dc._UIA_PRELUDE.replace("$req = [Console]::In.ReadToEnd() | ConvertFrom-Json\n", "")
TREE_BODY = dc._UIA_TREE[len(dc._UIA_PRELUDE):].replace("; exit }", "; return }")
CACHED = r"""
function DoCached($req) {
  $cr = New-Object System.Windows.Automation.CacheRequest
  foreach ($p in @($AE::NameProperty, $AE::ControlTypeProperty, $AE::BoundingRectangleProperty, $AE::IsEnabledProperty,
                   $AE::IsOffscreenProperty, $AE::IsPasswordProperty, $AE::IsKeyboardFocusableProperty,
                   $AE::IsInvokePatternAvailableProperty, $AE::IsTogglePatternAvailableProperty,
                   $AE::IsValuePatternAvailableProperty, $AE::IsSelectionItemPatternAvailableProperty,
                   $AE::IsExpandCollapsePatternAvailableProperty)) { $cr.Add($p) }
  $cr.TreeScope = [System.Windows.Automation.TreeScope]::Subtree
  $cr.TreeFilter = [System.Windows.Automation.Automation]::ControlViewCondition
  $cr.AutomationElementMode = [System.Windows.Automation.AutomationElementMode]::None
  $h = $cr.Activate()
  try { $root = $AE::FromHandle([IntPtr][long]$req.handle) } finally { $h.Dispose() }
  $nodes = New-Object System.Collections.ArrayList
  $stack = New-Object System.Collections.Stack
  $stack.Push(@($root, '', 0))
  while ($stack.Count -gt 0 -and $nodes.Count -lt $req.max_nodes) {
    $it = $stack.Pop(); $e = $it[0]; $c = $e.Cached
    [void]$nodes.Add(@{ path = $it[1]; role = ($c.ControlType.ProgrammaticName -replace '^ControlType\.',''); name = $c.Name;
                        enabled = $c.IsEnabled; password = $c.IsPassword })
    if ($it[2] -ge $req.max_depth) { continue }
    $i = 0
    foreach ($ch in $e.CachedChildren) { $stack.Push(@($ch, $(if ($it[1] -eq '') { "$i" } else { "$($it[1]).$i" }), ($it[2] + 1))); $i++ }
  }
  Emit @{ ok = $true; nodes = $nodes.Count }
}
"""
WORKER = PRELUDE + "function DoTree($req) {\n" + TREE_BODY + "\n}\n" + CACHED + r"""
while (($line = [Console]::In.ReadLine()) -ne $null) {
  $req = $line | ConvertFrom-Json
  try { if ($req.kind -eq 'cached') { DoCached $req } else { DoTree $req } } catch { Emit @{ ok = $false; error = "$_" } }
  [Console]::Out.WriteLine(''); [Console]::Out.Flush()
}
"""


class Worker:
    def __init__(self):
        t = time.perf_counter()
        self.p = subprocess.Popen([dc._powershell(), "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
                                   "-Command", WORKER], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                  text=True, encoding="utf-8", errors="replace",
                                  creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        self.call({"kind": "cached", "handle": 0, "path": "", "max_nodes": 1, "max_depth": 0})   # warm
        self.start_ms = (time.perf_counter() - t) * 1000

    def call(self, req):
        self.p.stdin.write(json.dumps(req) + "\n")
        self.p.stdin.flush()
        line = self.p.stdout.readline()
        return json.loads(line[line.index("{"):]) if "{" in line else {"ok": False, "error": line}

    def close(self):
        self.p.stdin.close()
        self.p.wait(5)


def ms(f):
    t = time.perf_counter()
    r = f()
    return (time.perf_counter() - t) * 1000, r


def main():
    scratch = tempfile.mkdtemp(prefix="doom-uia-")
    before = {w["handle"] for w in dc.list_windows()}
    subprocess.Popen(["calc.exe"])
    os.startfile("ms-settings:")
    subprocess.Popen(["explorer.exe", scratch])
    time.sleep(6)
    new = [w for w in dc.list_windows() if w["handle"] not in before]
    worker = Worker()
    out = {"worker_start_ms": round(worker.start_ms)}
    for w in new:
        h = w["handle"]
        req = {"handle": h, "path": "", "max_nodes": dc.MAX_NODES, "max_depth": dc.MAX_DEPTH}
        today = [ms(lambda: dc.read_tree(h)) for _ in range(RUNS)]
        walk = [ms(lambda: worker.call(req)) for _ in range(RUNS)]
        cached = [ms(lambda: worker.call({**req, "kind": "cached"})) for _ in range(RUNS)]
        out[f"{w['app']} ({w['title'][:30]})"] = {
            "nodes_today": len(today[-1][1].get("nodes", [])),
            "today_ms_median": round(statistics.median(t for t, _ in today)),
            "worker_walk_ms_median": round(statistics.median(t for t, _ in walk)),
            "worker_cached_ms_median": round(statistics.median(t for t, _ in cached)),
            "nodes_cached": cached[-1][1].get("nodes"),
        }
    worker.close()
    WM_CLOSE = 0x0010
    for w in new:
        ctypes.windll.user32.PostMessageW(ctypes.c_void_p(w["handle"]), WM_CLOSE, 0, 0)
    print(json.dumps(out, indent=1))


if __name__ == "__main__":
    main()
