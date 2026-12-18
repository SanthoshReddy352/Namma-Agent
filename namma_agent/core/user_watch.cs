// Phase 26.6: Doom's watch on the user (Windows). Hosted by uia_host.ps1 (Entry NammaWatch.Watcher)
// and started by core/user_watch.py while the agent drives the computer (and a minute after).
//
// Low-level mouse and keyboard hooks on a thread of their own with its own message loop, in a
// process that does nothing else: a hook that takes longer than LowLevelHooksTimeout (~300 ms) is
// removed by Windows, and while a hook runs the user's mouse waits, so it must never sit behind
// Python's GIL. The callbacks only classify and return; lines go out through a writer thread.
//
// What leaves this process (JSON lines on stdout), and nothing more:
//   {"ev":"user","kind":"move|click|wheel|key"}    the user stepped in (at most one per 200 ms)
//   {"ev":"esc","t":<event ms>}                     the user pressed Esc (for "Esc twice")
//   {"ev":"key_up","vk":<n>}                        a watched key (the Doom chord) was let go
//   {"ev":"session","what":"lock|logoff|console_disconnect|remote_disconnect"}
//   {"ev":"power","what":"suspend"}   {"ev":"display"}
//   {"ev":"tick","idle_ms":<since any input>,"hook_ms":<since the last hook call>,"hooked":bool}
// No other key is ever named: this is not a key logger.
//
// Ours or the user's: an event with LLMHF_INJECTED / LLKHF_INJECTED *and* dwExtraInfo = 0x4E414D41
// (the tag win_input.py puts on every event it sends) is the agent's; anything else is the user's,
// including other programs' injected input (an on-screen keyboard is the user too).
//
// Commands (JSON lines on stdin): {"op":"arm","grace_ms":n}  {"op":"disarm"}
//   {"op":"watch","vks":[..]}  {"op":"reinstall"}  {"op":"drop"} (tests: unhook, as Windows would)
//   {"op":"debug","on":bool} (diagnostics: describe mouse moves; never keys)
//   {"op":"ping"}. stdin closing ends the process.
using System;
using System.Collections.Concurrent;
using System.Collections.Generic;
using System.Runtime.InteropServices;
using System.Text;
using System.Threading;
using System.Web.Script.Serialization;

namespace NammaWatch {

public static class Watcher {
    const uint TAG = 0x4E414D41;
    const int WH_KEYBOARD_LL = 13, WH_MOUSE_LL = 14;
    const uint WM_MOUSEMOVE = 0x200, WM_LBUTTONDOWN = 0x201, WM_RBUTTONDOWN = 0x204, WM_MBUTTONDOWN = 0x207,
               WM_MOUSEWHEEL = 0x20A, WM_XBUTTONDOWN = 0x20B, WM_MOUSEHWHEEL = 0x20E;
    const uint WM_TIMER = 0x113, WM_WTSSESSION_CHANGE = 0x2B1, WM_POWERBROADCAST = 0x218, WM_DISPLAYCHANGE = 0x7E,
               WM_APP_REINSTALL = 0x8001, WM_APP_DROP = 0x8002, WM_QUIT = 0x12, WM_CLOSE = 0x10;
    const int SLACK = 6;              // pixels the user's own moves may add up to before they count
    const int USER_EVERY_MS = 200;    // at most one "user" line this often
    const int TICK_MS = 500;

    delegate IntPtr HookProc(int nCode, IntPtr wParam, IntPtr lParam);
    delegate IntPtr WndProc(IntPtr hWnd, uint msg, IntPtr wParam, IntPtr lParam);

    [StructLayout(LayoutKind.Sequential)] struct POINT { public int x, y; }
    [StructLayout(LayoutKind.Sequential)] struct MSLL { public POINT pt; public uint mouseData, flags, time; public UIntPtr extra; }
    [StructLayout(LayoutKind.Sequential)] struct KBLL { public uint vk, scan, flags, time; public UIntPtr extra; }
    [StructLayout(LayoutKind.Sequential)] struct MSG { public IntPtr hwnd; public uint message; public IntPtr wParam, lParam; public uint time; public POINT pt; }
    [StructLayout(LayoutKind.Sequential)] struct LASTINPUTINFO { public uint cbSize, dwTime; }
    [StructLayout(LayoutKind.Sequential, CharSet = CharSet.Unicode)]
    struct WNDCLASS { public uint style; public WndProc proc; public int cls, wnd; public IntPtr inst, icon, cursor, bg;
                      public string menu, name; }

    [DllImport("user32.dll", SetLastError = true)] static extern IntPtr SetWindowsHookExW(int id, HookProc fn, IntPtr mod, uint tid);
    [DllImport("user32.dll")] static extern bool UnhookWindowsHookEx(IntPtr h);
    [DllImport("user32.dll")] static extern IntPtr CallNextHookEx(IntPtr h, int n, IntPtr w, IntPtr l);
    [DllImport("kernel32.dll", CharSet = CharSet.Unicode)] static extern IntPtr GetModuleHandleW(string name);
    [DllImport("user32.dll", CharSet = CharSet.Unicode)] static extern ushort RegisterClassW(ref WNDCLASS c);
    [DllImport("user32.dll", CharSet = CharSet.Unicode)] static extern IntPtr CreateWindowExW(uint ex, string cls, string title,
        uint style, int x, int y, int w, int h, IntPtr parent, IntPtr menu, IntPtr inst, IntPtr param);
    [DllImport("user32.dll")] static extern IntPtr DefWindowProcW(IntPtr h, uint m, IntPtr w, IntPtr l);
    [DllImport("user32.dll")] static extern int GetMessageW(out MSG m, IntPtr h, uint a, uint b);
    [DllImport("user32.dll")] static extern bool TranslateMessage(ref MSG m);
    [DllImport("user32.dll")] static extern IntPtr DispatchMessageW(ref MSG m);
    [DllImport("user32.dll")] static extern bool PostMessageW(IntPtr h, uint m, IntPtr w, IntPtr l);
    [DllImport("user32.dll")] static extern UIntPtr SetTimer(IntPtr h, UIntPtr id, uint ms, IntPtr fn);
    [DllImport("user32.dll")] static extern bool DestroyWindow(IntPtr h);
    [DllImport("user32.dll")] static extern void PostQuitMessage(int code);
    [DllImport("user32.dll")] static extern bool GetLastInputInfo(ref LASTINPUTINFO i);
    [DllImport("user32.dll")] static extern short GetAsyncKeyState(int vk);
    [DllImport("user32.dll")] static extern bool GetCursorPos(out POINT p);
    [DllImport("user32.dll")] static extern bool SetProcessDpiAwarenessContext(IntPtr ctx);
    [DllImport("wtsapi32.dll")] static extern bool WTSRegisterSessionNotification(IntPtr h, uint flags);
    [DllImport("wtsapi32.dll")] static extern bool WTSUnRegisterSessionNotification(IntPtr h);
    [DllImport("kernel32.dll")] static extern uint GetTickCount();

    static HookProc mouseFn = MouseProc, keyFn = KeyProc;   // kept alive: Windows holds only a pointer
    static WndProc wndFn = WindowProc;
    static IntPtr mouseHook = IntPtr.Zero, keyHook = IntPtr.Zero, hwnd = IntPtr.Zero;
    static volatile bool armed;
    static volatile bool debugMouse;      // diagnostics: describe mouse moves (never keys)
    static uint graceUntil;
    static uint lastHook;
    static int lastX, lastY; static bool havePos;
    static int userDx, userDy;
    static uint lastUserLine;
    static readonly HashSet<uint> down = new HashSet<uint>();       // the user's keys held now (repeats)
    static readonly HashSet<uint> baseline = new HashSet<uint>();   // held when armed (the Doom chord)
    static readonly HashSet<uint> watched = new HashSet<uint>();
    static readonly object keyLock = new object();
    static readonly BlockingCollection<string> outbox = new BlockingCollection<string>();

    static void Emit(string json) { outbox.Add(json); }

    static bool Later(uint a, uint b) { return (int)(a - b) > 0; }        // tick counts wrap

    static void User(string kind, uint t) {
        if (!armed || Later(graceUntil, t)) return;
        if (lastUserLine != 0 && (int)(t - lastUserLine) < USER_EVERY_MS) return;
        lastUserLine = t == 0 ? 1 : t;
        Emit("{\"ev\":\"user\",\"kind\":\"" + kind + "\"}");
    }

    static IntPtr MouseProc(int nCode, IntPtr wParam, IntPtr lParam) {
        if (nCode >= 0) {
            try {
                MSLL m = (MSLL)Marshal.PtrToStructure(lParam, typeof(MSLL));
                uint msg = (uint)wParam.ToInt64();
                lastHook = m.time == 0 ? GetTickCount() : m.time;
                bool ours = (m.flags & 1) != 0 && m.extra.ToUInt64() == TAG;
                if (msg == WM_MOUSEMOVE) {
                    if (debugMouse) Emit("{\"ev\":\"dbg\",\"x\":" + m.pt.x + ",\"y\":" + m.pt.y + ",\"flags\":" + m.flags +
                                         ",\"extra\":" + m.extra.ToUInt64() + "}");
                    if (!ours && havePos) {
                        if (!armed || Later(graceUntil, lastHook)) { userDx = 0; userDy = 0; }
                        else {
                            userDx += m.pt.x - lastX; userDy += m.pt.y - lastY;
                            if (Math.Abs(userDx) > SLACK || Math.Abs(userDy) > SLACK) { userDx = 0; userDy = 0; User("move", lastHook); }
                        }
                    }
                    lastX = m.pt.x; lastY = m.pt.y; havePos = true;
                } else if (!ours) {
                    if (msg == WM_LBUTTONDOWN || msg == WM_RBUTTONDOWN || msg == WM_MBUTTONDOWN || msg == WM_XBUTTONDOWN) User("click", lastHook);
                    else if (msg == WM_MOUSEWHEEL || msg == WM_MOUSEHWHEEL) User("wheel", lastHook);
                }
            } catch { }
        }
        return CallNextHookEx(IntPtr.Zero, nCode, wParam, lParam);
    }

    static IntPtr KeyProc(int nCode, IntPtr wParam, IntPtr lParam) {
        if (nCode >= 0) {
            try {
                KBLL k = (KBLL)Marshal.PtrToStructure(lParam, typeof(KBLL));
                lastHook = k.time == 0 ? GetTickCount() : k.time;
                bool ours = (k.flags & 0x10) != 0 && k.extra.ToUInt64() == TAG;
                if (!ours) {
                    bool up = (k.flags & 0x80) != 0;
                    lock (keyLock) {
                        if (up) {
                            down.Remove(k.vk); baseline.Remove(k.vk);
                            if (watched.Contains(k.vk)) Emit("{\"ev\":\"key_up\",\"vk\":" + k.vk + "}");
                        } else if (down.Add(k.vk) && !baseline.Contains(k.vk)) {   // not a repeat, not held since arming
                            if (k.vk == 0x1B && armed) Emit("{\"ev\":\"esc\",\"t\":" + lastHook + "}");
                            User("key", lastHook);
                        }
                    }
                }
            } catch { }
        }
        return CallNextHookEx(IntPtr.Zero, nCode, wParam, lParam);
    }

    static void Hook() {
        Unhook();
        IntPtr mod = GetModuleHandleW(null);
        mouseHook = SetWindowsHookExW(WH_MOUSE_LL, mouseFn, mod, 0);
        keyHook = SetWindowsHookExW(WH_KEYBOARD_LL, keyFn, mod, 0);
        lastHook = GetTickCount();
        SeedPos();
    }

    static void SeedPos() {          // the first move after this counts from here
        POINT p;
        if (GetCursorPos(out p)) { lastX = p.x; lastY = p.y; havePos = true; }
    }

    static void Unhook() {
        if (mouseHook != IntPtr.Zero) { UnhookWindowsHookEx(mouseHook); mouseHook = IntPtr.Zero; }
        if (keyHook != IntPtr.Zero) { UnhookWindowsHookEx(keyHook); keyHook = IntPtr.Zero; }
    }

    static IntPtr WindowProc(IntPtr h, uint msg, IntPtr w, IntPtr l) {
        long wp = w.ToInt64();
        switch (msg) {
            case WM_TIMER: {
                var li = new LASTINPUTINFO(); li.cbSize = 8;
                uint now = GetTickCount();
                long idle = GetLastInputInfo(ref li) ? (long)(uint)(now - li.dwTime) : -1;
                Emit("{\"ev\":\"tick\",\"idle_ms\":" + idle + ",\"hook_ms\":" + (uint)(now - lastHook) +
                     ",\"hooked\":" + (mouseHook != IntPtr.Zero && keyHook != IntPtr.Zero ? "true" : "false") + "}");
                return IntPtr.Zero;
            }
            case WM_WTSSESSION_CHANGE: {
                string what = wp == 7 ? "lock" : wp == 6 ? "logoff" : wp == 2 ? "console_disconnect" : wp == 4 ? "remote_disconnect" : null;
                if (what != null) Emit("{\"ev\":\"session\",\"what\":\"" + what + "\"}");
                break;
            }
            case WM_POWERBROADCAST:
                if (wp == 4) Emit("{\"ev\":\"power\",\"what\":\"suspend\"}");      // PBT_APMSUSPEND
                return new IntPtr(1);
            case WM_DISPLAYCHANGE:
                Emit("{\"ev\":\"display\"}");
                break;
            case WM_APP_REINSTALL: Hook(); return IntPtr.Zero;
            case WM_APP_DROP:          // tests: unhook the way Windows does (our handles stay set)
                UnhookWindowsHookEx(mouseHook); UnhookWindowsHookEx(keyHook); return IntPtr.Zero;
            case WM_CLOSE:
                Unhook(); WTSUnRegisterSessionNotification(h); DestroyWindow(h); PostQuitMessage(0);
                return IntPtr.Zero;
        }
        return DefWindowProcW(h, msg, w, l);
    }

    static void Loop(object ready) {
        IntPtr inst = GetModuleHandleW(null);
        var wc = new WNDCLASS(); wc.proc = wndFn; wc.inst = inst; wc.name = "NammaDoomWatch";
        RegisterClassW(ref wc);
        // A hidden top-level window: message-only windows get no broadcasts (power, display).
        hwnd = CreateWindowExW(0x80 /*TOOLWINDOW*/, "NammaDoomWatch", "", 0, 0, 0, 0, 0, IntPtr.Zero, IntPtr.Zero, inst, IntPtr.Zero);
        WTSRegisterSessionNotification(hwnd, 0);                 // this session only
        SetTimer(hwnd, new UIntPtr(1), TICK_MS, IntPtr.Zero);
        Hook();
        ((ManualResetEvent)ready).Set();
        MSG m;
        while (GetMessageW(out m, IntPtr.Zero, 0, 0) > 0) { TranslateMessage(ref m); DispatchMessageW(ref m); }
        Unhook();
    }

    static void Arm(int graceMs) {
        lock (keyLock) {
            baseline.Clear();
            for (int vk = 1; vk < 0xFF; vk++)
                if (vk != 0xE7 && (GetAsyncKeyState(vk) & 0x8000) != 0) baseline.Add((uint)vk);
        }
        userDx = 0; userDy = 0;
        if (!havePos) SeedPos();
        graceUntil = GetTickCount() + (uint)Math.Max(0, graceMs);
        armed = true;
    }

    public static void Serve() {
        try { SetProcessDpiAwarenessContext(new IntPtr(-4)); } catch { }
        Console.InputEncoding = new UTF8Encoding(false);
        var stdout = new System.IO.StreamWriter(Console.OpenStandardOutput(), new UTF8Encoding(false));
        stdout.AutoFlush = true;
        var writer = new Thread(() => {
            foreach (var line in outbox.GetConsumingEnumerable()) {
                try { stdout.WriteLine(line); } catch { Environment.Exit(0); }
            }
        });
        writer.IsBackground = true; writer.Start();
        var ready = new ManualResetEvent(false);
        var loop = new Thread(Loop); loop.IsBackground = true; loop.Start(ready);
        ready.WaitOne(10000);
        bool ok = mouseHook != IntPtr.Zero && keyHook != IntPtr.Zero;
        Emit("{\"ready\":" + (ok ? "true" : "false") + ",\"pid\":" + System.Diagnostics.Process.GetCurrentProcess().Id +
             (ok ? "" : ",\"error\":\"SetWindowsHookEx failed (" + Marshal.GetLastWin32Error() + ")\"") + "}");
        var json = new JavaScriptSerializer();
        string text;
        while ((text = Console.In.ReadLine()) != null) {
            Dictionary<string, object> req;
            try { req = json.Deserialize<Dictionary<string, object>>(text); } catch { continue; }
            if (req == null || !req.ContainsKey("op")) continue;
            string op = Convert.ToString(req["op"]);
            if (op == "arm") Arm(req.ContainsKey("grace_ms") ? Convert.ToInt32(req["grace_ms"]) : 0);
            else if (op == "disarm") armed = false;
            else if (op == "watch") {
                lock (keyLock) {
                    watched.Clear();
                    var list = req.ContainsKey("vks") ? req["vks"] as System.Collections.ArrayList : null;
                    if (list != null) foreach (var v in list) watched.Add(Convert.ToUInt32(v));
                }
            }
            else if (op == "reinstall") PostMessageW(hwnd, WM_APP_REINSTALL, IntPtr.Zero, IntPtr.Zero);
            else if (op == "drop") PostMessageW(hwnd, WM_APP_DROP, IntPtr.Zero, IntPtr.Zero);
            else if (op == "debug") debugMouse = req.ContainsKey("on") && Convert.ToBoolean(req["on"]);
            else if (op == "ping") Emit("{\"ev\":\"pong\"}");
        }
        PostMessageW(hwnd, WM_CLOSE, IntPtr.Zero, IntPtr.Zero);
        loop.Join(2000);
        outbox.CompleteAdding();
        writer.Join(1000);
    }
}
}
