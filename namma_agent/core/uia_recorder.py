"""Phase 21.8 (desktop): record and replay a flow in a Windows app through UI Automation.

Windows only. A small C# helper (compiled in memory by Windows PowerShell's
``Add-Type`` against the UIAutomationClient assemblies that ship with Windows — no
download) runs as a child process:

* ``record <app>`` — listens for UI Automation *Invoked* events (buttons, menu items)
  and *focus changes* (to read what was typed into a field when the owner leaves it)
  in windows whose title or process matches ``<app>`` only. Each event is one JSON line
  with semantic selectors: name, AutomationId, control type, class name, plus the
  process and window title. Password fields are never read (``IsPassword``).
* ``serve`` — reads one step per line (tab-separated, base64 fields), finds the
  window, then the element (AutomationId → name + control type → name), and runs it:
  Invoke / Toggle / Select / ValuePattern.SetValue, or a click at its centre as the last
  resort. Answers ``ok`` or ``notfound`` with the window's clickable elements.

PowerShell script-block event handlers can't run on UI Automation's threads, which is
why the handlers are C#.
"""
from __future__ import annotations

import base64
import json
import os
import platform
import queue
import subprocess
import threading
from typing import Optional

from namma_agent.core.recorded_skills import Step, compile_events

CSHARP = r"""
using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.Text;
using System.Threading;
using System.Windows.Automation;
using System.Runtime.InteropServices;

public static class NammaUia {
    static readonly object Gate = new object();
    static string App = "";
    static AutomationElement LastEdit = null;

    static string Esc(string s) {
        if (s == null) return "";
        var b = new StringBuilder();
        foreach (char c in s) {
            if (c == '"' || c == '\\') { b.Append('\\').Append(c); }
            else if (c < ' ') { b.Append("\\u").Append(((int)c).ToString("x4")); }
            else b.Append(c);
        }
        return b.ToString();
    }
    static string ProcName(int pid) { try { return Process.GetProcessById(pid).ProcessName; } catch { return ""; } }
    static AutomationElement TopWindow(AutomationElement el) {
        var w = TreeWalker.ControlViewWalker; var root = AutomationElement.RootElement;
        AutomationElement cur = el, top = el;
        try { while (cur != null && !Automation.Compare(cur, root)) { top = cur; cur = w.GetParent(cur); } } catch { }
        return top;
    }
    static bool Matches(AutomationElement el, out string proc, out string win) {
        proc = ""; win = "";
        try {
            proc = ProcName(el.Current.ProcessId);
            var top = TopWindow(el);
            win = top.Current.Name ?? "";
            var app = App.ToLowerInvariant();
            if (app.Length == 0) return false;
            var topProc = ProcName(top.Current.ProcessId).ToLowerInvariant();
            return win.ToLowerInvariant().Contains(app) || proc.ToLowerInvariant() == app || topProc == app;
        } catch { return false; }
    }
    static string Target(AutomationElement el) {
        var c = el.Current;
        return "{\"name\":\"" + Esc(c.Name) + "\",\"automation_id\":\"" + Esc(c.AutomationId) +
               "\",\"control_type\":\"" + Esc(c.ControlType.ProgrammaticName.Replace("ControlType.", "")) +
               "\",\"class_name\":\"" + Esc(c.ClassName) + "\"}";
    }
    static void Emit(string action, AutomationElement el, string value, string proc, string win) {
        string line = "{\"action\":\"" + action + "\",\"target\":" + Target(el) + ",\"value\":\"" + Esc(value) +
                      "\",\"process\":\"" + Esc(proc) + "\",\"window\":\"" + Esc(win) + "\"}";
        lock (Gate) { Console.Out.WriteLine(line); Console.Out.Flush(); }
    }
    static void FlushEdit() {
        var e = LastEdit; LastEdit = null;
        if (e == null) return;
        try {
            string proc, win;
            if (!Matches(e, out proc, out win)) return;
            if (e.Current.IsPassword) { lock (Gate) { Console.Out.WriteLine("{\"action\":\"skip\"}"); Console.Out.Flush(); } return; }
            object p;
            if (e.TryGetCurrentPattern(ValuePattern.Pattern, out p)) Emit("set_value", e, ((ValuePattern)p).Current.Value, proc, win);
        } catch { }
    }

    public static void Record(string app) {
        App = app ?? "";
        var root = AutomationElement.RootElement;
        Automation.AddAutomationEventHandler(InvokePattern.InvokedEvent, root, TreeScope.Subtree, (s, e) => {
            var el = s as AutomationElement; if (el == null) return;
            string proc, win;
            if (Matches(el, out proc, out win)) { FlushEdit(); Emit("invoke", el, "", proc, win); }
        });
        Automation.AddAutomationFocusChangedEventHandler((s, e) => {
            var el = s as AutomationElement; if (el == null) return;
            FlushEdit();
            try {
                var ct = el.Current.ControlType;
                if (ct == ControlType.Edit || ct == ControlType.Document) LastEdit = el;
            } catch { }
        });
        lock (Gate) { Console.Out.WriteLine("{\"action\":\"ready\"}"); Console.Out.Flush(); }
        while (true) { var l = Console.In.ReadLine(); if (l == null || l.Trim() == "stop") break; }
        FlushEdit();
        Automation.RemoveAllEventHandlers();
        lock (Gate) { Console.Out.WriteLine("{\"action\":\"done\"}"); Console.Out.Flush(); }
    }

    static string B(string s) { return Encoding.UTF8.GetString(Convert.FromBase64String(s ?? "")); }

    static AutomationElement FindWindow(string window, string process) {
        var wins = AutomationElement.RootElement.FindAll(TreeScope.Children, Condition.TrueCondition);
        AutomationElement byProc = null;
        foreach (AutomationElement w in wins) {
            try {
                var n = (w.Current.Name ?? "").ToLowerInvariant();
                if (window.Length > 0 && n == window.ToLowerInvariant()) return w;
                if (window.Length > 0 && n.Contains(window.ToLowerInvariant()) && byProc == null) byProc = w;
                if (process.Length > 0 && ProcName(w.Current.ProcessId).ToLowerInvariant() == process.ToLowerInvariant() && byProc == null) byProc = w;
            } catch { }
        }
        return byProc;
    }
    static ControlType CT(string name) {
        foreach (var f in typeof(ControlType).GetFields()) {
            if (f.Name == name) return (ControlType)f.GetValue(null);
        }
        return null;
    }
    static AutomationElement Find(AutomationElement win, string id, string name, string ct) {
        if (id.Length > 0) {
            var all = win.FindAll(TreeScope.Descendants, new PropertyCondition(AutomationElement.AutomationIdProperty, id));
            if (all.Count == 1) return all[0];
            if (all.Count > 1 && name.Length > 0) foreach (AutomationElement a in all) if (a.Current.Name == name) return a;
        }
        if (name.Length > 0) {
            var c = CT(ct);
            Condition cond = new PropertyCondition(AutomationElement.NameProperty, name);
            if (c != null) cond = new AndCondition(cond, new PropertyCondition(AutomationElement.ControlTypeProperty, c));
            var hit = win.FindFirst(TreeScope.Descendants, cond);
            if (hit != null) return hit;
            hit = win.FindFirst(TreeScope.Descendants, new PropertyCondition(AutomationElement.NameProperty, name));
            if (hit != null) return hit;
        }
        return null;
    }
    [DllImport("user32.dll")] static extern bool SetCursorPos(int x, int y);
    [DllImport("user32.dll")] static extern void mouse_event(uint f, uint dx, uint dy, uint d, UIntPtr e);
    static string Clickables(AutomationElement win) {
        var sb = new StringBuilder(); int n = 0;
        var cond = new OrCondition(new PropertyCondition(AutomationElement.IsInvokePatternAvailableProperty, true),
                                   new PropertyCondition(AutomationElement.IsValuePatternAvailableProperty, true),
                                   new PropertyCondition(AutomationElement.IsTogglePatternAvailableProperty, true));
        foreach (AutomationElement e in win.FindAll(TreeScope.Descendants, cond)) {
            try {
                var c = e.Current; if (c.IsOffscreen) continue;
                sb.Append("\n- ").Append(c.ControlType.ProgrammaticName.Replace("ControlType.", "")).Append(" \"").Append(c.Name).Append("\"");
                if (!string.IsNullOrEmpty(c.AutomationId)) sb.Append(" [").Append(c.AutomationId).Append("]");
                if (++n >= 60) break;
            } catch { }
        }
        return sb.ToString();
    }
    static string Do(string action, string process, string window, string id, string name, string ct, string value) {
        var win = FindWindow(window, process);
        if (win == null) return "nowindow";
        var el = Find(win, id, name, ct);
        if (el == null) return "notfound" + Clickables(win);
        object p;
        if (action == "set_value") {
            if (el.Current.IsPassword) return "refused: a password field";
            if (el.TryGetCurrentPattern(ValuePattern.Pattern, out p)) { ((ValuePattern)p).SetValue(value); return "ok"; }
            return "notfound: it can't be typed into" + Clickables(win);
        }
        if (el.TryGetCurrentPattern(InvokePattern.Pattern, out p)) { ((InvokePattern)p).Invoke(); return "ok"; }
        if (el.TryGetCurrentPattern(TogglePattern.Pattern, out p)) { ((TogglePattern)p).Toggle(); return "ok"; }
        if (el.TryGetCurrentPattern(SelectionItemPattern.Pattern, out p)) { ((SelectionItemPattern)p).Select(); return "ok"; }
        var r = el.Current.BoundingRectangle;
        if (r.IsEmpty) return "notfound: it isn't on screen" + Clickables(win);
        SetCursorPos((int)(r.Left + r.Width / 2), (int)(r.Top + r.Height / 2));
        mouse_event(0x02, 0, 0, 0, UIntPtr.Zero); mouse_event(0x04, 0, 0, 0, UIntPtr.Zero);
        return "ok";
    }
    public static void Serve() {
        Console.Out.WriteLine("ready"); Console.Out.Flush();
        while (true) {
            var l = Console.In.ReadLine();
            if (l == null || l.Trim() == "stop") break;
            var f = l.Split('\t');
            string res;
            try {
                if (f.Length < 7) res = "error: bad step";
                else res = Do(B(f[0]), B(f[1]), B(f[2]), B(f[3]), B(f[4]), B(f[5]), B(f[6]));
            } catch (Exception ex) { res = "error: " + ex.GetType().Name + ": " + ex.Message; }
            Console.Out.WriteLine(Convert.ToBase64String(Encoding.UTF8.GetBytes(res))); Console.Out.Flush();
        }
    }
}
"""


def available() -> bool:
    return platform.system() == "Windows"


def _script(entry: str) -> str:
    src = CSHARP.replace("'", "''")
    return ("$ErrorActionPreference = 'Stop'\n"
            "[Console]::OutputEncoding = [System.Text.Encoding]::UTF8\n"
            "[Console]::InputEncoding = [System.Text.Encoding]::UTF8\n"
            "Add-Type -ReferencedAssemblies UIAutomationClient,UIAutomationTypes,WindowsBase "
            f"-TypeDefinition '{src}'\n{entry}\n")


def _spawn(entry: str) -> tuple[subprocess.Popen, str]:
    """The helper runs from a temp script file, so its stdin is the C# side's alone."""
    import tempfile
    fd, path = tempfile.mkstemp(prefix="namma_uia_", suffix=".ps1")
    with os.fdopen(fd, "w", encoding="utf-8-sig") as f:
        f.write(_script(entry))
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0
    p = subprocess.Popen(
        ["powershell.exe", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-STA", "-File", path],
        stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        text=True, encoding="utf-8", errors="replace", creationflags=flags)
    return p, path


def _b64(s: str) -> str:
    return base64.b64encode((s or "").encode("utf-8")).decode("ascii")


def step_line(step: Step, value: str) -> str:
    """One ``serve`` request: action, process, window, automation id, name, control type, value."""
    t = step.target or {}
    fields = [step.action, step.process, step.window, t.get("automation_id", ""), t.get("name", ""),
              t.get("control_type", ""), value]
    return "\t".join(_b64(f) for f in fields)


def parse_record_line(line: str) -> Optional[dict]:
    line = (line or "").strip()
    if not line.startswith("{"):
        return None
    try:
        d = json.loads(line)
    except ValueError:
        return None
    return d if isinstance(d, dict) else None


class _Proc:
    """A helper child process with a reader thread (stdout lines into a queue)."""

    def __init__(self, entry: str):
        self.p, self._path = _spawn(entry)
        self.lines: "queue.Queue[Optional[str]]" = queue.Queue()
        threading.Thread(target=self._read, daemon=True).start()

    def _read(self) -> None:
        assert self.p.stdout is not None
        for line in self.p.stdout:
            self.lines.put(line.rstrip("\r\n"))
        self.lines.put(None)

    def send(self, line: str) -> None:
        assert self.p.stdin is not None
        self.p.stdin.write(line + "\n")
        self.p.stdin.flush()

    def wait_for(self, pred, timeout: float) -> Optional[str]:
        import time
        end = time.time() + timeout
        while time.time() < end:
            try:
                line = self.lines.get(timeout=max(0.05, end - time.time()))
            except queue.Empty:
                break
            if line is None:
                return None
            if pred(line):
                return line
        return None

    def error_text(self) -> str:
        try:
            self.p.kill()
            return (self.p.stderr.read() if self.p.stderr else "")[-600:]
        except Exception:  # noqa: BLE001
            return ""

    def close(self) -> None:
        try:
            self.send("stop")
        except Exception:  # noqa: BLE001
            pass
        try:
            self.p.wait(timeout=5)
        except Exception:  # noqa: BLE001
            self.p.kill()
        try:
            os.unlink(self._path)
        except OSError:
            pass


class UiaRecorder:
    """One recording at a time: ``start(app)`` … the owner works … ``stop()`` → steps."""

    def __init__(self):
        self._proc: Optional[_Proc] = None
        self.app = ""
        self.name = ""

    @property
    def active(self) -> bool:
        return self._proc is not None

    def start(self, name: str, app: str) -> None:
        if not available():
            raise RuntimeError("Recording a desktop app needs Windows (UI Automation).")
        if not app.strip():
            raise ValueError("Say which app to record (its window title or process name, e.g. Calculator).")
        proc = _Proc(f"[NammaUia]::Record('{app.strip().replace(chr(39), '')}')")
        if proc.wait_for(lambda ln: '"ready"' in ln, 60) is None:
            raise RuntimeError("The UI Automation helper didn't start: " + proc.error_text())
        self._proc, self.app, self.name = proc, app.strip(), name

    def stop(self) -> tuple[list[Step], int]:
        proc, self._proc = self._proc, None
        if proc is None:
            return [], 0
        proc.send("stop")
        events: list[dict] = []
        import time
        end = time.time() + 15
        while time.time() < end:
            try:
                line = proc.lines.get(timeout=1)
            except queue.Empty:
                continue
            if line is None:
                break
            d = parse_record_line(line)
            if d is None:
                continue
            if d.get("action") == "done":
                break
            if d.get("action") not in ("ready",):
                events.append(d)
        proc.close()
        return compile_events(events, "desktop")


class UiaRunner:
    """Replays steps through one ``serve`` helper."""

    def __init__(self):
        self._proc: Optional[_Proc] = None

    def __enter__(self) -> "UiaRunner":
        if not available():
            raise RuntimeError("Replaying a desktop app needs Windows (UI Automation).")
        self._proc = _Proc("[NammaUia]::Serve()")
        if self._proc.wait_for(lambda ln: ln.strip() == "ready", 60) is None:
            raise RuntimeError("The UI Automation helper didn't start: " + self._proc.error_text())
        return self

    def __exit__(self, *exc) -> None:
        if self._proc is not None:
            self._proc.close()

    def run(self, step: Step, value: str) -> str:
        assert self._proc is not None
        self._proc.send(step_line(step, value))
        line = self._proc.wait_for(lambda ln: True, 30)
        if line is None:
            return "error: the helper stopped"
        try:
            return base64.b64decode(line).decode("utf-8", "replace")
        except ValueError:
            return "error: " + line[:200]
