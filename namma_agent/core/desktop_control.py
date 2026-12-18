"""Phase 24.6 (Lab: ``desktop_control``): other apps' windows through accessibility trees.

The agent reads a window as a list of elements (role, name, value, what it can do)
and acts on one element by its path, before ever falling back to screenshots:

* **Windows:** UI Automation, through Windows PowerShell's built-in .NET
  ``System.Windows.Automation`` (no extra package);
* **macOS:** the AX API, through ``osascript`` (JavaScript for Automation and System
  Events; the app needs Accessibility permission in System Settings);
* **Linux:** AT-SPI, through ``pyatspi`` when installed.

Safety, in code:

* an element is addressed by its **path** in the tree read just before
  (``0.3.1``) *and* its role and name; if the window changed and the element at that
  path is no longer the same, the action is refused and the agent must read again;
* a password field's value is never read, and typing into one is refused (logins go
  through the vault);
* every action is a destructive tool, so the approval gate asks first, and Lab
  tools never run while the feature is off;
* reads are a taint source (``desktop_ui``): what other apps show was written by
  other people.
"""
from __future__ import annotations

import json
import os
import platform
import re
import shutil
import subprocess
from typing import Any, Optional

MAX_NODES = 250
MAX_DEPTH = 14
ACTIONS = ("click", "toggle", "expand", "collapse", "select", "set_value", "type", "focus", "press", "scroll")
#: scroll's directions (UIA ScrollPattern / ScrollItemPattern; Windows, 26.5).
SCROLL_DIRECTIONS = ("up", "down", "left", "right", "into_view")
#: Keys `press` may send (SendKeys / osascript names), each optionally with ctrl/alt/shift.
KEYS = {
    "enter": "{ENTER}", "tab": "{TAB}", "escape": "{ESC}", "backspace": "{BACKSPACE}",
    "delete": "{DELETE}", "up": "{UP}", "down": "{DOWN}", "left": "{LEFT}", "right": "{RIGHT}",
    "home": "{HOME}", "end": "{END}", "pageup": "{PGUP}", "pagedown": "{PGDN}", "space": " ",
    **{f"f{i}": f"{{F{i}}}" for i in range(1, 13)},
}
_PATH_RE = re.compile(r"^\d{1,4}(\.\d{1,4}){0,30}$|^$")


class DesktopControlError(Exception):
    pass


def backend() -> str:
    s = platform.system()
    if s == "Windows":
        return "uia"
    if s == "Darwin":
        return "ax"
    return "atspi"


# ── pure helpers (tested on every OS) ─────────────────────────────────────────

def sendkeys_escape(text: str) -> str:
    """Literal text for SendKeys: wrap its special characters in braces."""
    out = []
    for ch in text:
        if ch in "+^%~(){}[]":
            out.append("{" + ch + "}")
        elif ch == "\n":
            out.append("{ENTER}")
        else:
            out.append(ch)
    return "".join(out)


def key_combo(spec: str) -> str:
    """``ctrl+s`` / ``enter`` / ``shift+tab`` → SendKeys. Raises on anything else."""
    parts = [p.strip().lower() for p in str(spec or "").split("+") if p.strip()]
    if not parts:
        raise DesktopControlError("Name a key, for example enter, tab, escape or ctrl+s.")
    *mods, key = parts
    mod_map = {"ctrl": "^", "control": "^", "alt": "%", "shift": "+"}
    if any(m not in mod_map for m in mods) or len(set(mods)) != len(mods):
        raise DesktopControlError("Modifiers can be ctrl, alt and shift.")
    if key in KEYS:
        base = KEYS[key]
    elif re.fullmatch(r"[a-z0-9]", key) and mods:
        base = key
    else:
        raise DesktopControlError(f"'{spec}' isn't a key I can press. Keys: {', '.join(KEYS)}, "
                                  "or ctrl/alt/shift with a letter or digit.")
    return "".join(mod_map[m] for m in mods) + base


def format_tree(window: dict, nodes: list[dict], truncated: bool) -> str:
    """The tree as compact lines the model reads: ``[0.3.1] button "Save" (click)``."""
    lines = [f"Window {window.get('handle')}: \"{window.get('title', '')}\" ({window.get('app', '')})"]
    for n in nodes:
        depth = n["path"].count(".") + 1 if n["path"] else 0
        bits = [f"[{n['path'] or 'root'}]", n.get("role", "?")]
        if n.get("name"):
            bits.append(json.dumps(n["name"][:80], ensure_ascii=False))
        if n.get("password"):
            bits.append("(password field)")
        elif n.get("value") not in (None, ""):
            bits.append("= " + json.dumps(str(n["value"])[:80], ensure_ascii=False))
        if n.get("state"):
            bits.append(n["state"])
        acts = [a for a in n.get("actions") or [] if a in ACTIONS]
        if acts:
            bits.append("(" + ", ".join(acts) + ")")
        if not n.get("enabled", True):
            bits.append("disabled")
        if n.get("offscreen"):
            bits.append("offscreen")
        lines.append("  " * min(depth, 12) + " ".join(bits))
    if truncated:
        lines.append(f"… cut at {len(nodes)} elements; read a deeper part with path=<path>.")
    if len(nodes) <= 1:
        lines.append("This window shows almost nothing to accessibility. Fall back to take_screenshot "
                     "and describe what you see, or ask the user.")
    return "\n".join(lines)


def check_path(path: str) -> str:
    p = str(path or "").strip()
    if not _PATH_RE.match(p):
        raise DesktopControlError("A path looks like 0.3.1 (from desktop_ui_tree).")
    return p


# ── Windows: UI Automation via PowerShell ─────────────────────────────────────

_UIA_PRELUDE = r"""
$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName UIAutomationClient
Add-Type -AssemblyName UIAutomationTypes
$req = [Console]::In.ReadToEnd() | ConvertFrom-Json
$AE = [System.Windows.Automation.AutomationElement]
$Walker = [System.Windows.Automation.TreeWalker]::ControlViewWalker
function Emit($o) { [Console]::Out.Write((ConvertTo-Json -InputObject $o -Depth 6 -Compress)) }
function Pats($e) {
  $out = @()
  foreach ($p in $e.GetSupportedPatterns()) { $out += ($p.ProgrammaticName -replace 'PatternIdentifiers\.Pattern$','') }
  return $out
}
function Node($e, $path) {
  $c = $e.Current
  $pats = Pats $e
  $acts = @()
  if ($pats -contains 'Invoke') { $acts += 'click' }
  if ($pats -contains 'Toggle') { $acts += 'toggle' }
  if ($pats -contains 'ExpandCollapse') { $acts += 'expand'; $acts += 'collapse' }
  if ($pats -contains 'SelectionItem') { $acts += 'select' }
  if (($pats -contains 'Value') -and -not $c.IsPassword) { $acts += 'set_value' }
  if ($c.IsKeyboardFocusable) { $acts += 'focus'; $acts += 'type' }
  $val = $null; $state = ''
  if (-not $c.IsPassword) {
    try { if ($pats -contains 'Value') { $val = $e.GetCurrentPattern([System.Windows.Automation.ValuePattern]::Pattern).Current.Value } } catch {}
  }
  try { if ($pats -contains 'Toggle') { $state = [string]$e.GetCurrentPattern([System.Windows.Automation.TogglePattern]::Pattern).Current.ToggleState } } catch {}
  try { if ($pats -contains 'ExpandCollapse') { $state = [string]$e.GetCurrentPattern([System.Windows.Automation.ExpandCollapsePattern]::Pattern).Current.ExpandCollapseState } } catch {}
  try { if ($pats -contains 'SelectionItem' -and $e.GetCurrentPattern([System.Windows.Automation.SelectionItemPattern]::Pattern).Current.IsSelected) { $state = 'selected' } } catch {}
  if ($val -ne $null -and $val.Length -gt 200) { $val = $val.Substring(0, 200) }
  $r = $c.BoundingRectangle
  $x = 0; $y = 0; $rect = $null
  if (-not $r.IsEmpty -and -not [double]::IsInfinity($r.Width) -and -not [double]::IsNaN($r.X)) {
    $x = [int]($r.X + $r.Width / 2); $y = [int]($r.Y + $r.Height / 2)
    $rect = @([int]$r.X, [int]$r.Y, [int]$r.Width, [int]$r.Height)
  }
  return @{ path = $path; role = ($c.ControlType.ProgrammaticName -replace '^ControlType\.',''); name = $c.Name;
            value = $val; state = $state; actions = $acts; enabled = $c.IsEnabled; offscreen = ($c.IsOffscreen -or ($x -eq 0 -and $y -eq 0));
            password = $c.IsPassword; x = $x; y = $y; rect = $rect; hwnd = [long]$c.NativeWindowHandle }
}
function Find($hwnd, $path) {
  $e = $AE::FromHandle([IntPtr][long]$hwnd)
  if ($path -eq '') { return $e }
  foreach ($i in $path.Split('.')) {
    $ch = $Walker.GetFirstChild($e)
    for ($k = 0; $k -lt [int]$i -and $ch -ne $null; $k++) { $ch = $Walker.GetNextSibling($ch) }
    if ($ch -eq $null) { return $null }
    $e = $ch
  }
  return $e
}
"""

_UIA_WINDOWS = _UIA_PRELUDE + r"""
$rows = @()
$cond = New-Object System.Windows.Automation.PropertyCondition($AE::ControlTypeProperty, [System.Windows.Automation.ControlType]::Window)
foreach ($w in $AE::RootElement.FindAll([System.Windows.Automation.TreeScope]::Children, $cond)) {
  $c = $w.Current
  if (-not $c.Name) { continue }
  $app = ''
  try { $app = (Get-Process -Id $c.ProcessId).ProcessName } catch {}
  $rows += @{ handle = [long]$c.NativeWindowHandle; title = $c.Name; app = $app; pid = $c.ProcessId }
}
Emit @{ ok = $true; windows = $rows }
"""

_UIA_TREE = _UIA_PRELUDE + r"""
$root = Find $req.handle $req.path
if ($root -eq $null) { Emit @{ ok = $false; error = 'That window or element is gone. List the windows again.' }; exit }
$nodes = New-Object System.Collections.ArrayList
$truncated = $false
$stack = New-Object System.Collections.Stack
$stack.Push(@($root, [string]$req.path, 0))
while ($stack.Count -gt 0) {
  $item = $stack.Pop(); $e = $item[0]; $p = $item[1]; $d = $item[2]
  if ($nodes.Count -ge $req.max_nodes) { $truncated = $true; break }
  [void]$nodes.Add((Node $e $p))
  if ($d -ge $req.max_depth) { continue }
  $kids = @(); $ch = $Walker.GetFirstChild($e); $i = 0
  while ($ch -ne $null) { $kids += ,@($ch, $(if ($p -eq '') { "$i" } else { "$p.$i" }), ($d + 1)); $ch = $Walker.GetNextSibling($ch); $i++ }
  for ($j = $kids.Count - 1; $j -ge 0; $j--) { $stack.Push($kids[$j]) }
}
$c = (Find $req.handle '').Current
$app = ''; try { $app = (Get-Process -Id $c.ProcessId).ProcessName } catch {}
Emit @{ ok = $true; window = @{ handle = $req.handle; title = $c.Name; app = $app }; nodes = $nodes; truncated = $truncated }
"""

_UIA_ACT = _UIA_PRELUDE + r"""
Add-Type -AssemblyName System.Windows.Forms
Add-Type @'
using System; using System.Runtime.InteropServices;
public static class NammaInput {
  [DllImport("user32.dll")] public static extern bool SetForegroundWindow(IntPtr h);
  [DllImport("user32.dll")] public static extern bool SetCursorPos(int x, int y);
  [DllImport("user32.dll")] public static extern void mouse_event(uint f, uint x, uint y, uint d, UIntPtr e);
}
'@
$e = Find $req.handle $req.path
if ($e -eq $null) { Emit @{ ok = $false; error = 'Nothing is at that path any more. Read the window again.' }; exit }
$n = Node $e $req.path
if ($n.role -ne $req.role -or $n.name -ne $req.name) {
  Emit @{ ok = $false; error = "The window changed: at $($req.path) there is now $($n.role) '$($n.name)', not $($req.role) '$($req.name)'. Read the window again." }; exit
}
if (-not $n.enabled) { Emit @{ ok = $false; error = 'That element is disabled.' }; exit }
$how = ''
switch ($req.action) {
  'click' {
    $pats = Pats $e
    if ($pats -contains 'Invoke') { $e.GetCurrentPattern([System.Windows.Automation.InvokePattern]::Pattern).Invoke(); $how = 'invoked' }
    elseif ($pats -contains 'Toggle') { $e.GetCurrentPattern([System.Windows.Automation.TogglePattern]::Pattern).Toggle(); $how = 'toggled' }
    elseif ($pats -contains 'SelectionItem') { $e.GetCurrentPattern([System.Windows.Automation.SelectionItemPattern]::Pattern).Select(); $how = 'selected' }
    elseif (-not $n.offscreen) {
      [void][NammaInput]::SetForegroundWindow([IntPtr][long]$req.handle); Start-Sleep -Milliseconds 150
      [void][NammaInput]::SetCursorPos($n.x, $n.y)
      [NammaInput]::mouse_event(2, 0, 0, 0, [UIntPtr]::Zero); [NammaInput]::mouse_event(4, 0, 0, 0, [UIntPtr]::Zero)
      $how = 'clicked with the mouse (no accessibility action)'
    } else { Emit @{ ok = $false; error = 'It has no click action and is off screen.' }; exit }
  }
  'toggle' { $e.GetCurrentPattern([System.Windows.Automation.TogglePattern]::Pattern).Toggle(); $how = 'toggled' }
  'expand' { $e.GetCurrentPattern([System.Windows.Automation.ExpandCollapsePattern]::Pattern).Expand(); $how = 'expanded' }
  'collapse' { $e.GetCurrentPattern([System.Windows.Automation.ExpandCollapsePattern]::Pattern).Collapse(); $how = 'collapsed' }
  'select' { $e.GetCurrentPattern([System.Windows.Automation.SelectionItemPattern]::Pattern).Select(); $how = 'selected' }
  'focus' { $e.SetFocus(); $how = 'focused' }
  'set_value' {
    if ($n.password) { Emit @{ ok = $false; error = 'That is a password field. Sign-ins go through the vault, not typing.' }; exit }
    $e.GetCurrentPattern([System.Windows.Automation.ValuePattern]::Pattern).SetValue([string]$req.text); $how = 'value set'
  }
  'type' {
    if ($n.password) { Emit @{ ok = $false; error = 'That is a password field. Sign-ins go through the vault, not typing.' }; exit }
    [void][NammaInput]::SetForegroundWindow([IntPtr][long]$req.handle); try { $e.SetFocus() } catch {}; Start-Sleep -Milliseconds 150
    [System.Windows.Forms.SendKeys]::SendWait([string]$req.keys); $how = 'typed'
  }
  'press' {
    [void][NammaInput]::SetForegroundWindow([IntPtr][long]$req.handle); try { $e.SetFocus() } catch {}; Start-Sleep -Milliseconds 150
    [System.Windows.Forms.SendKeys]::SendWait([string]$req.keys); $how = 'pressed'
  }
}
Start-Sleep -Milliseconds 250
$after = $null; try { $after = Node $e $req.path } catch {}
Emit @{ ok = $true; done = $how; after = $after }
"""


def _powershell() -> str:
    exe = shutil.which("powershell") or shutil.which("powershell.exe")
    if not exe:
        sysroot = os.environ.get("SystemRoot", r"C:\Windows")
        cand = os.path.join(sysroot, "System32", "WindowsPowerShell", "v1.0", "powershell.exe")
        exe = cand if os.path.exists(cand) else ""
    if not exe:
        raise DesktopControlError("Windows PowerShell wasn't found, so UI Automation can't run.")
    return exe


def _run_uia(script: str, req: dict, timeout: float = 45.0) -> dict:
    try:
        cp = subprocess.run(
            [_powershell(), "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-Command", script],
            input=json.dumps(req), capture_output=True, text=True, encoding="utf-8", errors="replace",
            timeout=timeout, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except subprocess.TimeoutExpired as exc:
        raise DesktopControlError("The window took too long to answer.") from exc
    out = (cp.stdout or "").strip()
    if not out:
        err = (cp.stderr or "").strip().splitlines()
        raise DesktopControlError("UI Automation failed: " + (err[0][:200] if err else f"exit {cp.returncode}"))
    try:
        return json.loads(out[out.index("{"):])
    except (ValueError, json.JSONDecodeError) as exc:
        raise DesktopControlError("UI Automation gave an answer I couldn't read.") from exc


# ── macOS: AX via osascript (JavaScript for Automation) ───────────────────────

_AX_JS = r"""
function run(argv) {
  const req = JSON.parse(argv[0]);
  const se = Application('System Events');
  function procs() { return se.applicationProcesses.whose({backgroundOnly: false})(); }
  if (req.op === 'windows') {
    const rows = [];
    procs().forEach((p, pi) => { try { p.windows().forEach((w, wi) => {
      rows.push({handle: pi * 1000 + wi, title: w.name() || '', app: p.name(), pid: p.unixId()}); }); } catch (e) {} });
    return JSON.stringify({ok: true, windows: rows});
  }
  const p = procs()[Math.floor(req.handle / 1000)], w = p.windows()[req.handle % 1000];
  function find(path) { let e = w; if (path === '') return e;
    for (const i of path.split('.')) { const k = e.uiElements(); if (+i >= k.length) return null; e = k[+i]; } return e; }
  function node(e, path) {
    let role = '', name = '', value = null, acts = [], enabled = true;
    try { role = e.role(); } catch (x) {} try { name = e.name() || e.description() || ''; } catch (x) {}
    const pw = role === 'AXSecureTextField';
    try { if (!pw) { value = e.value(); if (value !== null && typeof value !== 'string') value = String(value); } } catch (x) {}
    try { acts = e.actions().map(a => a.name()); } catch (x) {} try { enabled = e.enabled(); } catch (x) {}
    const m = {AXPress: 'click', AXShowMenu: 'expand', AXPick: 'select', AXConfirm: 'click'};
    const out = []; acts.forEach(a => { if (m[a] && out.indexOf(m[a]) < 0) out.push(m[a]); });
    if (role === 'AXTextField' || role === 'AXTextArea') { out.push('set_value'); out.push('focus'); }
    return {path, role: role.replace(/^AX/, ''), name, value: value && value.slice(0, 200), actions: out, enabled, password: pw};
  }
  const root = find(req.path || '');
  if (!root) return JSON.stringify({ok: false, error: 'That window or element is gone. List the windows again.'});
  if (req.op === 'tree') {
    const nodes = []; let truncated = false; const stack = [[root, req.path || '', 0]];
    while (stack.length) { const [e, path, d] = stack.pop();
      if (nodes.length >= req.max_nodes) { truncated = true; break; }
      nodes.push(node(e, path)); if (d >= req.max_depth) continue;
      let kids = []; try { kids = e.uiElements(); } catch (x) {}
      for (let i = kids.length - 1; i >= 0; i--) stack.push([kids[i], path === '' ? String(i) : path + '.' + i, d + 1]); }
    return JSON.stringify({ok: true, window: {handle: req.handle, title: w.name() || '', app: p.name()}, nodes, truncated});
  }
  const n = node(root, req.path);
  if (n.role !== req.role || n.name !== req.name) return JSON.stringify({ok: false,
    error: 'The window changed: at ' + req.path + ' there is now ' + n.role + " '" + n.name + "'. Read the window again."});
  if (n.password && (req.action === 'set_value' || req.action === 'type'))
    return JSON.stringify({ok: false, error: 'That is a password field. Sign-ins go through the vault, not typing.'});
  const act = {click: 'AXPress', expand: 'AXShowMenu', select: 'AXPick'}[req.action];
  if (act) root.actions[act].perform();
  else if (req.action === 'set_value') root.value = req.text;
  else if (req.action === 'focus' || req.action === 'type' || req.action === 'press') { root.focused = true;
    if (req.action === 'type') se.keystroke(req.text); if (req.action === 'press') se.keyCode(req.key_code, {using: req.modifiers || []}); }
  else return JSON.stringify({ok: false, error: 'That action is not available here.'});
  delay(0.25);
  return JSON.stringify({ok: true, done: req.action, after: node(root, req.path)});
}
"""
_MAC_KEYCODES = {"enter": 36, "tab": 48, "escape": 53, "backspace": 51, "delete": 117, "up": 126, "down": 125,
                 "left": 123, "right": 124, "home": 115, "end": 119, "pageup": 116, "pagedown": 121, "space": 49}


def _run_ax(req: dict, timeout: float = 45.0) -> dict:
    if not shutil.which("osascript"):
        raise DesktopControlError("osascript wasn't found.")
    try:
        cp = subprocess.run(["osascript", "-l", "JavaScript", "-e", _AX_JS, json.dumps(req)],
                            capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout)
    except subprocess.TimeoutExpired as exc:
        raise DesktopControlError("The window took too long to answer.") from exc
    if cp.returncode != 0:
        msg = (cp.stderr or "").strip()
        if "not allowed assistive access" in msg or "-1719" in msg or "-25211" in msg:
            raise DesktopControlError("macOS needs Accessibility permission for this app: System Settings → "
                                      "Privacy & Security → Accessibility.")
        raise DesktopControlError("The accessibility call failed: " + msg[:200])
    return json.loads(cp.stdout)


# ── Linux: AT-SPI via pyatspi ────────────────────────────────────────────────

def _atspi():
    try:
        import pyatspi  # type: ignore
        return pyatspi
    except Exception as exc:  # noqa: BLE001
        raise DesktopControlError("AT-SPI needs pyatspi: install python3-pyatspi (Debian/Ubuntu) or "
                                  "python3-atspi (Fedora), and run the agent with the system Python.") from exc


def _atspi_windows() -> list[dict]:
    pa = _atspi()
    rows = []
    desk = pa.Registry.getDesktop(0)
    for ai in range(desk.childCount):
        app = desk.getChildAtIndex(ai)
        if app is None:
            continue
        for wi in range(app.childCount):
            w = app.getChildAtIndex(wi)
            if w is not None and w.name:
                rows.append({"handle": ai * 1000 + wi, "title": w.name, "app": app.name, "pid": app.get_process_id()})
    return rows


def _atspi_find(handle: int, path: str):
    pa = _atspi()
    desk = pa.Registry.getDesktop(0)
    e = desk.getChildAtIndex(handle // 1000)
    e = e.getChildAtIndex(handle % 1000) if e is not None else None
    for i in [p for p in path.split(".") if p]:
        if e is None or int(i) >= e.childCount:
            return None
        e = e.getChildAtIndex(int(i))
    return e


def _atspi_node(e, path: str) -> dict:
    pa = _atspi()
    role = e.getRoleName()
    pw = role == "password text"
    acts, value = [], None
    try:
        ai = e.queryAction()
        names = [ai.getName(i) for i in range(ai.nActions)]
        if any(n in ("click", "press", "activate") for n in names):
            acts.append("click")
        if "toggle" in names:
            acts.append("toggle")
        if "expand or contract" in names:
            acts += ["expand", "collapse"]
    except NotImplementedError:
        pass
    if not pw:
        try:
            t = e.queryText()
            value = t.getText(0, min(t.characterCount, 200))
            acts.append("set_value")
        except NotImplementedError:
            pass
    st = e.getState()
    return {"path": path, "role": role, "name": e.name or "", "value": value, "actions": acts,
            "enabled": st.contains(pa.STATE_ENABLED), "password": pw}


# ── the public API ────────────────────────────────────────────────────────────

def list_windows() -> list[dict]:
    b = backend()
    if b == "uia":
        out = _native("windows") or _run_uia(_UIA_WINDOWS, {})
    elif b == "ax":
        out = _run_ax({"op": "windows"})
    else:
        return _atspi_windows()
    if not out.get("ok"):
        raise DesktopControlError(out.get("error") or "Couldn't list the windows.")
    return list(out.get("windows") or [])


def read_tree(handle: int, path: str = "", max_nodes: int = MAX_NODES, max_depth: int = MAX_DEPTH) -> dict:
    path = check_path(path)
    req = {"handle": int(handle), "path": path, "max_nodes": max(10, min(int(max_nodes), 600)),
           "max_depth": max(1, min(int(max_depth), 30))}
    b = backend()
    if b == "uia":
        out = _native("tree", **req) or _run_uia(_UIA_TREE, req)
    elif b == "ax":
        out = _run_ax({"op": "tree", **req})
    else:
        root = _atspi_find(int(handle), path)
        if root is None:
            raise DesktopControlError("That window or element is gone. List the windows again.")
        nodes, stack, trunc = [], [(root, path, 0)], False
        while stack:
            e, p, d = stack.pop()
            if len(nodes) >= req["max_nodes"]:
                trunc = True
                break
            nodes.append(_atspi_node(e, p))
            if d < req["max_depth"]:
                for i in range(e.childCount - 1, -1, -1):
                    stack.append((e.getChildAtIndex(i), f"{p}.{i}" if p else str(i), d + 1))
        out = {"ok": True, "window": {"handle": handle, "title": root.name, "app": ""}, "nodes": nodes,
               "truncated": trunc}
    if not out.get("ok"):
        raise DesktopControlError(out.get("error") or "Couldn't read that window.")
    nodes = out.get("nodes") or []
    if isinstance(nodes, dict):          # ConvertTo-Json flattens a one-item list
        nodes = [nodes]
    _guard_passwords(nodes)
    for n in nodes:
        n.pop("has_value", None)
        if n.get("password"):
            n["value"] = None
        if not isinstance(n.get("actions"), list):
            n["actions"] = [n["actions"]] if n.get("actions") else []
    return {"window": out.get("window") or {}, "nodes": nodes, "truncated": bool(out.get("truncated"))}


def _password_hwnd(hwnd: int) -> bool:
    """An edit box with the password style (ES_PASSWORD), whatever UI Automation calls it."""
    if os.name != "nt" or not hwnd:
        return False
    import ctypes
    user32 = ctypes.windll.user32
    if not user32.IsWindow(ctypes.c_void_p(hwnd)):
        return False
    cls = ctypes.create_unicode_buffer(256)
    user32.GetClassNameW(ctypes.c_void_p(hwnd), cls, 256)
    return "edit" in cls.value.lower() and bool(user32.GetWindowLongW(ctypes.c_void_p(hwnd), -16) & 0x20)


def _guard_passwords(nodes: list) -> None:
    """Never read a password box's text. Seen live (26.4): with the managed UI Automation client a
    classic or WinForms password box came back as a bare "Pane" with IsPassword false and its
    *text as the name*. Its window style still says it's a password box, so check that too."""
    for n in nodes:
        try:
            hwnd = int(n.pop("hwnd", 0) or 0)
        except (TypeError, ValueError):
            hwnd = 0
        n["native"] = bool(hwnd)          # a real child window (a classic or WinForms control)
        if n.get("password") or _password_hwnd(hwnd):
            n["password"] = True
            n["value"] = None
            if str(n.get("role") or "") != "Edit" or hwnd:
                n["name"] = ""


def act(handle: int, path: str, role: str, name: str, action: str, text: str = "", key: str = "") -> dict:
    """Do one thing to one element, after checking it is still the one the agent read."""
    path = check_path(path)
    if action not in ACTIONS:
        raise DesktopControlError(f"Actions: {', '.join(ACTIONS)}.")
    req: dict[str, Any] = {"handle": int(handle), "path": path, "role": str(role or ""), "name": str(name or ""),
                           "action": action, "text": str(text or "")}
    if action in ("set_value", "type") and not text:
        raise DesktopControlError("Give the text to enter.")
    if len(req["text"]) > 4000:
        raise DesktopControlError("That text is too long (4,000 characters at most).")
    if action == "scroll" and req["text"] not in SCROLL_DIRECTIONS:
        raise DesktopControlError(f"scroll needs text = one of {', '.join(SCROLL_DIRECTIONS)}.")
    _no_secrets(req["text"])
    b = backend()
    if b == "uia":
        native = _native_act(req, key)
        if native is not None:
            return native
        if action == "scroll":
            raise DesktopControlError("Scrolling an element needs the UI Automation worker; use desktop_point scroll.")
        if action == "type":
            req["keys"] = sendkeys_escape(req["text"])
        elif action == "press":
            req["keys"] = key_combo(key)
        out = _run_uia(_UIA_ACT, req)
    elif b == "ax":
        if action == "press":
            parts = [p.strip().lower() for p in key.split("+") if p.strip()]
            if not parts or parts[-1] not in _MAC_KEYCODES:
                raise DesktopControlError(f"Keys: {', '.join(_MAC_KEYCODES)}.")
            req["key_code"] = _MAC_KEYCODES[parts[-1]]
            req["modifiers"] = [{"ctrl": "control down", "alt": "option down", "shift": "shift down",
                                 "cmd": "command down"}[m] for m in parts[:-1] if m in ("ctrl", "alt", "shift", "cmd")]
        out = _run_ax({"op": "act", **req})
    else:
        e = _atspi_find(int(handle), path)
        if e is None:
            raise DesktopControlError("Nothing is at that path any more. Read the window again.")
        n = _atspi_node(e, path)
        if n["role"] != req["role"] or n["name"] != req["name"]:
            raise DesktopControlError(f"The window changed: at {path} there is now {n['role']} '{n['name']}'. "
                                      "Read the window again.")
        if n["password"] and action in ("set_value", "type"):
            raise DesktopControlError("That is a password field. Sign-ins go through the vault, not typing.")
        if action in ("click", "toggle", "expand", "collapse"):
            e.queryAction().doAction(0)
        elif action in ("set_value", "type"):
            e.queryEditableText().setTextContents(req["text"])
        elif action == "focus":
            e.queryComponent().grabFocus()
        else:
            raise DesktopControlError("That action isn't available with AT-SPI yet.")
        out = {"ok": True, "done": action, "after": _atspi_node(e, path)}
    if not out.get("ok"):
        raise DesktopControlError(out.get("error") or "That didn't work.")
    after = out.get("after") or {}
    if after.get("password"):
        after["value"] = None
    return {"done": out.get("done") or action, "after": after}


def _no_secrets(text: str) -> None:
    if not text:
        return
    try:
        from namma_agent.core.secrets import redact
    except ImportError:
        return
    if redact(text) != text:
        raise DesktopControlError("That text holds a saved secret. Sign-ins go through the vault; "
                                  "never type secrets into other apps.")


def _native(op: str, **req) -> Optional[dict]:
    """Ask the UI Automation worker (26.5); None = it isn't usable, use the one-shot scripts."""
    from namma_agent.core import uia_native
    try:
        return uia_native.call(op, **req)
    except uia_native.WorkerError:
        return None
    except uia_native.CallTimeout as exc:
        raise DesktopControlError(str(exc)) from exc


def _native_act(req: dict, key: str) -> Optional[dict]:
    """Act through the worker: background patterns first (no mouse); typing and keys as real,
    tagged input into the focused element, then read back. None = worker unusable."""
    from namma_agent.core import desktop_screen as ds
    from namma_agent.core import win_input as wi
    action = req["action"]
    if action == "press":
        try:
            rule, why = wi.key_rule(key, desktop_front=wi.desktop_in_front())
        except wi.InputError as exc:
            raise DesktopControlError(str(exc)) from exc
        if rule == "block":
            raise DesktopControlError(why)
    if action in ("type", "press"):
        try:
            wi.check_uipi(req["handle"])
            if action == "type":
                wi.check_type_length(req["text"])
        except wi.InputError as exc:
            raise DesktopControlError(str(exc)) from exc
    out = _native("act", **req)
    if out is None:
        return None
    if not out.get("ok"):
        if out.get("need_point"):
            n = out.get("node") or {}
            return {"done": "", "need_point": [int(n.get("x") or 0), int(n.get("y") or 0)],
                    "offscreen": bool(n.get("offscreen")), "after": {}}
        raise DesktopControlError(out.get("error") or "That didn't work.")
    if action not in ("type", "press"):
        after = _clean_after(out.get("after"))
        return {"done": out.get("done") or action, "after": after}
    node = out.get("node") or {}
    if action == "type" and node.get("password"):
        raise DesktopControlError("That is a password field. Sign-ins go through the vault, not typing.")
    try:
        how = ds.focus(req["handle"], allow_click=True)
        if action == "press":
            wi.press(key)
            return {"done": f"pressed {key}", "after": {}, "focus": how}
        typed = wi.type_text(req["text"], target_root=wi.root_of(req["handle"]) or req["handle"])
    except wi.Interrupted as exc:
        ds.interrupted(str(exc))
        raise ds.MouseMoved(str(exc)) from exc
    except wi.InputError as exc:
        raise DesktopControlError(str(exc)) from exc
    readback = ds._readback(req["text"], req["handle"], req["path"])
    after = _clean_after((_native("value", handle=req["handle"], path=req["path"]) or {}).get("node"))
    return {"done": f"typed {typed} characters", "after": after, "readback": readback, "focus": how}


def _clean_after(after) -> dict:
    after = dict(after or {})
    after.pop("has_value", None)
    if after:
        _guard_passwords([after])
    if after.get("password"):
        after["value"] = None
    return after


def describe_action(handle: int, path: str, role: str, name: str, action: str, text: str = "", key: str = "") -> str:
    """The approval card's line: what exactly is about to happen."""
    what = {"click": "Click", "toggle": "Toggle", "expand": "Expand", "collapse": "Collapse", "select": "Select",
            "focus": "Focus", "set_value": "Set the value of", "type": "Type into", "press": "Press a key in",
            "scroll": "Scroll"}.get(action, action)
    tail = ""
    if action in ("set_value", "type") and text:
        tail = f": {json.dumps(text[:120], ensure_ascii=False)}"
    elif action == "press":
        tail = f": {key}"
    elif action == "scroll" and text:
        tail = f" {text}"
    return f"{what} {role} \"{name}\" at [{path}] in window {handle}{tail}"


def available() -> str:
    """"" when this OS can do it, else why not."""
    b = backend()
    try:
        if b == "uia":
            _powershell()
        elif b == "ax" and not shutil.which("osascript"):
            return "osascript wasn't found."
        elif b == "atspi":
            _atspi()
    except DesktopControlError as exc:
        return str(exc)
    return ""
