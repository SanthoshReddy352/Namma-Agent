// Phase 26.5: the UI Automation worker (Windows). Compiled once by uia_host.ps1 when the worker
// starts; core/uia_native.py runs it as one long-lived process and talks JSON lines to it.
//
// Why native: the managed System.Windows.Automation client on Windows 11 gave classic Win32 and
// WinForms controls (Character Map's buttons, a WinForms form) as bare "Pane"s with no patterns
// (seen live in 26.4). The native COM client (CUIAutomation8) uses UIA core's own Win32/MSAA
// proxies, so a Button has Invoke, an Edit has Value and IsPassword.
//
// Why by hand: no interop assembly ships with Windows. The interfaces below declare only the
// methods we call; every other slot is a placeholder (_NN) so the vtable positions match. The
// slots were read from UIAutomationCore.dll's own type library (26.5's check script compares
// them again: scripts/doom_spike/check_uia_slots.ps1).
//
// Safety: a password box's text is never read here (IsPassword, or an Edit window with the
// ES_PASSWORD style); its name is blanked too, since WinForms reported the text as the name.
using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.Runtime.InteropServices;
using System.Text;
using System.Web.Script.Serialization;

namespace NammaUia {

[StructLayout(LayoutKind.Sequential)]
public struct URect { public int left, top, right, bottom; }

[ComImport, Guid("352ffba8-0973-437c-a61f-f64cafd81df9"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
public interface IUiaCondition { }

[ComImport, Guid("30cbe57d-d9d0-452a-ab13-7ac5ac4825ee"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
public interface IUia {
  void _03(); void _04();
  IUiaElement GetRootElement();                                              // 5
  IUiaElement ElementFromHandle(IntPtr hwnd);                                // 6
  void _07();
  IUiaElement GetFocusedElement();                                           // 8
  void _09();
  IUiaElement ElementFromHandleBuildCache(IntPtr hwnd, IUiaCacheRequest cr); // 10
  void _11();
  IUiaElement GetFocusedElementBuildCache(IUiaCacheRequest cr);              // 12
  void _13();
  IUiaTreeWalker get_ControlViewWalker();                                    // 14
  void _15(); void _16(); void _17();
  IUiaCondition get_ControlViewCondition();                                  // 18
  void _19();
  IUiaCacheRequest CreateCacheRequest();                                     // 20
  IUiaCondition CreateTrueCondition();                                       // 21
  void _22();
  IUiaCondition CreatePropertyCondition(int propertyId, [MarshalAs(UnmanagedType.Struct)] object value); // 23
}

[ComImport, Guid("34723aff-0c9d-49d0-9896-7ab52df8cd8a"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
public interface IUia2 {
  void _03(); void _04(); void _05(); void _06(); void _07(); void _08(); void _09(); void _10();
  void _11(); void _12(); void _13(); void _14(); void _15(); void _16(); void _17(); void _18();
  void _19(); void _20(); void _21(); void _22(); void _23(); void _24(); void _25(); void _26();
  void _27(); void _28(); void _29(); void _30(); void _31(); void _32(); void _33(); void _34();
  void _35(); void _36(); void _37(); void _38(); void _39(); void _40(); void _41(); void _42();
  void _43(); void _44(); void _45(); void _46(); void _47(); void _48(); void _49(); void _50();
  void _51(); void _52(); void _53(); void _54(); void _55(); void _56(); void _57(); void _58();
  void _59();
  uint get_ConnectionTimeout();                                              // 60
  void set_ConnectionTimeout(uint ms);                                       // 61
  uint get_TransactionTimeout();                                             // 62
  void set_TransactionTimeout(uint ms);                                      // 63
}

[ComImport, Guid("d22108aa-8ac5-49a5-837b-37bbb3d7591e"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
public interface IUiaElement {
  void SetFocus();                                                           // 3
  void _04(); void _05();
  IUiaElementArray FindAll(int scope, IUiaCondition condition);              // 6
  void _07();
  IUiaElementArray FindAllBuildCache(int scope, IUiaCondition condition, IUiaCacheRequest cr); // 8
  IUiaElement BuildUpdatedCache(IUiaCacheRequest cr);                        // 9
  [return: MarshalAs(UnmanagedType.Struct)] object GetCurrentPropertyValue(int id);  // 10
  void _11();
  [return: MarshalAs(UnmanagedType.Struct)] object GetCachedPropertyValue(int id);   // 12
  void _13(); void _14(); void _15();
  [return: MarshalAs(UnmanagedType.IUnknown)] object GetCurrentPattern(int id);      // 16
  void _17(); void _18();
  IUiaElementArray GetCachedChildren();                                      // 19
  int get_CurrentProcessId();                                                // 20
  int get_CurrentControlType();                                              // 21
  void _22();
  [return: MarshalAs(UnmanagedType.BStr)] string get_CurrentName();          // 23
  void _24(); void _25(); void _26(); void _27(); void _28(); void _29(); void _30(); void _31();
  void _32(); void _33(); void _34(); void _35(); void _36(); void _37(); void _38(); void _39();
  void _40(); void _41(); void _42();
  URect get_CurrentBoundingRectangle();                                      // 43
  void _44(); void _45(); void _46(); void _47(); void _48(); void _49(); void _50(); void _51();
  int get_CachedProcessId();                                                 // 52
  int get_CachedControlType();                                               // 53
  void _54();
  [return: MarshalAs(UnmanagedType.BStr)] string get_CachedName();           // 55
  void _56(); void _57(); void _58();
  int get_CachedIsKeyboardFocusable();                                       // 59
  int get_CachedIsEnabled();                                                 // 60
  void _61(); void _62(); void _63(); void _64(); void _65(); void _66();
  int get_CachedIsPassword();                                                // 67
  IntPtr get_CachedNativeWindowHandle();                                     // 68
  void _69();
  int get_CachedIsOffscreen();                                               // 70
  void _71(); void _72(); void _73(); void _74();
  URect get_CachedBoundingRectangle();                                       // 75
}

[ComImport, Guid("b32a92b5-bc25-4078-9c08-d7ee95c48e03"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
public interface IUiaCacheRequest {
  void AddProperty(int propertyId);                                          // 3
  void AddPattern(int patternId);                                            // 4
  void _05(); void _06();
  void set_TreeScope(int scope);                                             // 7
  void _08();
  void set_TreeFilter(IUiaCondition filter);                                 // 9
  void _10();
  void set_AutomationElementMode(int mode);                                  // 11
}

[ComImport, Guid("14314595-b4bc-4055-95f2-58f2e42c9855"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
public interface IUiaElementArray {
  int get_Length();                                                          // 3
  IUiaElement GetElement(int index);                                         // 4
}

[ComImport, Guid("4042c624-389c-4afc-a630-9df854a541fc"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
public interface IUiaTreeWalker {
  void _03();
  IUiaElement GetFirstChildElement(IUiaElement element);                     // 4
  void _05();
  IUiaElement GetNextSiblingElement(IUiaElement element);                    // 6
}

[ComImport, Guid("fb377fbe-8ea6-46d5-9c73-6499642d3059"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
public interface IUiaInvoke { void Invoke(); }

[ComImport, Guid("a94cd8b1-0844-4cd6-9d2d-640537ab39e9"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
public interface IUiaValue {
  void SetValue([MarshalAs(UnmanagedType.BStr)] string val);                // 3
  [return: MarshalAs(UnmanagedType.BStr)] string get_CurrentValue();         // 4
  int get_CurrentIsReadOnly();                                               // 5
}

[ComImport, Guid("94cf8058-9b8d-4ab9-8bfd-4cd0a33c8c70"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
public interface IUiaToggle { void Toggle(); int get_CurrentToggleState(); }

[ComImport, Guid("619be086-1f4e-4ee4-bafa-210128738730"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
public interface IUiaExpandCollapse { void Expand(); void Collapse(); int get_CurrentExpandCollapseState(); }

[ComImport, Guid("a8efa66a-0fda-421a-9194-38021f3578ea"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
public interface IUiaSelectionItem { void Select(); }

[ComImport, Guid("828055ad-355b-4435-86d5-3b51c14a9b1b"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
public interface IUiaLegacy {
  void Select(int flags);                                                    // 3
  void DoDefaultAction();                                                    // 4
  void SetValue([MarshalAs(UnmanagedType.BStr)] string val);                // 5
}

[ComImport, Guid("88f4d42a-e881-459d-a77c-73bbbb7e02dc"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
public interface IUiaScroll { void Scroll(int horizontalAmount, int verticalAmount); }

[ComImport, Guid("b488300f-d015-4f19-9c29-bb595e3645ef"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
public interface IUiaScrollItem { void ScrollIntoView(); }

[ComImport, Guid("e22ad333-b25f-460c-83d0-0581107395c9")] class CUIAutomation8 { }
[ComImport, Guid("ff48dba4-60ef-4201-aa87-54103eef594e")] class CUIAutomation { }

public class UiaFail : Exception { public UiaFail(string m) : base(m) { } }

public static class Worker {
  // properties
  const int P_RECT = 30001, P_PID = 30002, P_TYPE = 30003, P_NAME = 30005, P_FOCUSABLE = 30009,
            P_ENABLED = 30010, P_CLASS = 30012, P_PASSWORD = 30019, P_HWND = 30020, P_OFFSCREEN = 30022,
            P_HAS_EXPAND = 30028, P_HAS_INVOKE = 30031, P_HAS_SCROLL = 30034, P_HAS_SCROLLITEM = 30035,
            P_HAS_SELITEM = 30036, P_HAS_TOGGLE = 30041, P_HAS_VALUE = 30043, P_VALUE = 30045,
            P_READONLY = 30046, P_EXPAND_STATE = 30070, P_SELECTED = 30079, P_TOGGLE_STATE = 30086,
            P_HAS_LEGACY = 30090, P_DEFAULT_ACTION = 30100;
  // patterns
  const int T_INVOKE = 10000, T_VALUE = 10002, T_SCROLL = 10004, T_EXPAND = 10005, T_SELITEM = 10010,
            T_TOGGLE = 10015, T_SCROLLITEM = 10017, T_LEGACY = 10018;
  const int SCOPE_ELEMENT = 1, SCOPE_CHILDREN = 2, SCOPE_SUBTREE = 7;
  const int CT_WINDOW = 50032;

  static readonly int[] PROPS = { P_NAME, P_TYPE, P_RECT, P_ENABLED, P_OFFSCREEN, P_PASSWORD, P_FOCUSABLE, P_HWND,
    P_CLASS, P_PID, P_HAS_INVOKE, P_HAS_TOGGLE, P_HAS_VALUE, P_HAS_SELITEM, P_HAS_EXPAND, P_HAS_LEGACY,
    P_HAS_SCROLL, P_HAS_SCROLLITEM, P_TOGGLE_STATE, P_EXPAND_STATE, P_SELECTED, P_READONLY, P_DEFAULT_ACTION };

  static readonly Dictionary<int, string> ROLES = new Dictionary<int, string> {
    {50000,"Button"},{50001,"Calendar"},{50002,"CheckBox"},{50003,"ComboBox"},{50004,"Edit"},{50005,"Hyperlink"},
    {50006,"Image"},{50007,"ListItem"},{50008,"List"},{50009,"Menu"},{50010,"MenuBar"},{50011,"MenuItem"},
    {50012,"ProgressBar"},{50013,"RadioButton"},{50014,"ScrollBar"},{50015,"Slider"},{50016,"Spinner"},
    {50017,"StatusBar"},{50018,"Tab"},{50019,"TabItem"},{50020,"Text"},{50021,"ToolBar"},{50022,"ToolTip"},
    {50023,"Tree"},{50024,"TreeItem"},{50025,"Custom"},{50026,"Group"},{50027,"Thumb"},{50028,"DataGrid"},
    {50029,"DataItem"},{50030,"Document"},{50031,"SplitButton"},{50032,"Window"},{50033,"Pane"},
    {50034,"Header"},{50035,"HeaderItem"},{50036,"Table"},{50037,"TitleBar"},{50038,"Separator"},
    {50039,"SemanticZoom"},{50040,"AppBar"} };

  static IUia uia;
  static IUiaTreeWalker walker;
  static IUiaCacheRequest crTree, crOne;
  static readonly JavaScriptSerializer json = new JavaScriptSerializer { MaxJsonLength = 64 * 1024 * 1024 };

  [DllImport("user32.dll")] static extern bool IsWindow(IntPtr h);
  [DllImport("user32.dll", CharSet = CharSet.Unicode)] static extern int GetClassName(IntPtr h, StringBuilder s, int n);
  [DllImport("user32.dll")] static extern int GetWindowLong(IntPtr h, int i);
  [DllImport("user32.dll")] static extern bool SetProcessDpiAwarenessContext(IntPtr ctx);
  [DllImport("user32.dll")] static extern IntPtr SetThreadDpiAwarenessContext(IntPtr ctx);

  static void Init() {
    // Physical pixels, as frames and SendInput use them. Without this, PowerShell (DPI-unaware)
    // got a DPI-unaware app's controls in unscaled 100 % pixels: at 125 % a real click on "Save"
    // landed ~160 px up and left of it (seen live in 26.5).
    try { if (!SetProcessDpiAwarenessContext(new IntPtr(-4))) SetThreadDpiAwarenessContext(new IntPtr(-4)); }
    catch (EntryPointNotFoundException) { }
    try { uia = (IUia)new CUIAutomation8(); }
    catch (COMException) { uia = (IUia)new CUIAutomation(); }
    try {   // a hung app answers "too slow" instead of hanging the worker (Windows 8+)
      var u2 = (IUia2)uia;
      u2.set_ConnectionTimeout(2000);
      u2.set_TransactionTimeout(5000);
    } catch (InvalidCastException) { }
    walker = uia.get_ControlViewWalker();
    crTree = Request(SCOPE_SUBTREE, true);
    crOne = Request(SCOPE_ELEMENT, false);
  }

  static IUiaCacheRequest Request(int scope, bool filter) {
    var cr = uia.CreateCacheRequest();
    foreach (var p in PROPS) cr.AddProperty(p);
    cr.set_TreeScope(scope);
    if (filter) cr.set_TreeFilter(uia.get_ControlViewCondition());
    cr.set_AutomationElementMode(1);   // full: current calls still work on the returned elements
    return cr;
  }

  // ── JSON lines ───────────────────────────────────────────────────────────
  public static void Serve() {
    Init();
    Emit(new Dictionary<string, object> { { "ok", true }, { "ready", true }, { "pid", Process.GetCurrentProcess().Id } });
    string line;
    while ((line = Console.In.ReadLine()) != null) {
      if (line.Trim().Length == 0) continue;
      Dictionary<string, object> req = null, res;
      try {
        req = json.Deserialize<Dictionary<string, object>>(line);
        res = Do(req);
      } catch (UiaFail e) {
        res = Fail(e.Message);
      } catch (COMException e) {
        res = Fail(Explain(e));
      } catch (InvalidCastException) {
        res = Fail("That element doesn't support that action.");
      } catch (Exception e) {
        res = Fail(e.GetType().Name + ": " + e.Message);
      }
      if (req != null && req.ContainsKey("id")) res["id"] = req["id"];
      Emit(res);
    }
  }

  static Dictionary<string, object> Fail(string m) {
    return new Dictionary<string, object> { { "ok", false }, { "error", m } };
  }

  static string Explain(COMException e) {
    switch ((uint)e.ErrorCode) {
      case 0x80040201: return "That element is gone. Read the window again.";
      case 0x80131505: return "The window took too long to answer.";
      case 0x80070005: return "Windows refused (that window may run as administrator).";
      case 0x80040200: return "That element is disabled.";
      case 0x80004005: return "The app refused that action.";
      default: return "UI Automation failed (0x" + ((uint)e.ErrorCode).ToString("X8") + ").";
    }
  }

  static void Emit(Dictionary<string, object> o) {
    string s = json.Serialize(o);
    var sb = new StringBuilder(s.Length + 16);
    foreach (char c in s) {          // ASCII only on the pipe: no console code page can mangle it
      if (c < 128) sb.Append(c); else sb.Append("\\u").Append(((int)c).ToString("x4"));
    }
    Console.Out.WriteLine(sb.ToString());
    Console.Out.Flush();
  }

  static string S(Dictionary<string, object> r, string k) { object v; return r.TryGetValue(k, out v) && v != null ? Convert.ToString(v) : ""; }
  static long L(Dictionary<string, object> r, string k) { object v; return r.TryGetValue(k, out v) && v != null ? Convert.ToInt64(v) : 0; }
  static int I(Dictionary<string, object> r, string k, int d) { object v; return r.TryGetValue(k, out v) && v != null ? Convert.ToInt32(v) : d; }

  static Dictionary<string, object> Do(Dictionary<string, object> r) {
    switch (S(r, "op")) {
      case "ping": return new Dictionary<string, object> { { "ok", true } };
      case "windows": return Windows();
      case "tree": return Tree(L(r, "handle"), S(r, "path"), I(r, "max_nodes", 250), I(r, "max_depth", 14));
      case "act": return Act(L(r, "handle"), S(r, "path"), S(r, "role"), S(r, "name"), S(r, "action"), S(r, "text"));
      case "value": return ValueOf(L(r, "handle"), S(r, "path"), I(r, "limit", 200));
      case "focused": return Focused(I(r, "limit", 200));
      case "focus": {   // bring a window (or one element) forward through UIA: a focus strategy (26.5)
        var e = Find(L(r, "handle"), S(r, "path"));
        if (e == null) throw new UiaFail("That window or element is gone.");
        e.SetFocus();
        return new Dictionary<string, object> { { "ok", true } };
      }
      default: throw new UiaFail("unknown op");
    }
  }

  // ── reading ──────────────────────────────────────────────────────────────
  static Dictionary<string, object> Windows() {
    var cond = uia.CreatePropertyCondition(P_TYPE, CT_WINDOW);
    var arr = uia.GetRootElement().FindAllBuildCache(SCOPE_CHILDREN, cond, crOne);
    var rows = new List<object>();
    int n = arr == null ? 0 : arr.get_Length();
    for (int i = 0; i < n; i++) {
      var w = arr.GetElement(i);
      string title = w.get_CachedName();
      if (string.IsNullOrEmpty(title)) continue;
      int pid = w.get_CachedProcessId();
      rows.Add(new Dictionary<string, object> { { "handle", w.get_CachedNativeWindowHandle().ToInt64() },
        { "title", title }, { "app", App(pid) }, { "pid", pid } });
    }
    return new Dictionary<string, object> { { "ok", true }, { "windows", rows } };
  }

  static string App(int pid) {
    try { return Process.GetProcessById(pid).ProcessName; } catch { return ""; }
  }

  static IUiaElement Find(long handle, string path) {
    var e = uia.ElementFromHandle(new IntPtr(handle));
    if (e == null) throw new UiaFail("That window is gone. List the windows again.");
    if (string.IsNullOrEmpty(path)) return e;
    foreach (var part in path.Split('.')) {
      int k = int.Parse(part);
      var ch = walker.GetFirstChildElement(e);
      for (int j = 0; j < k && ch != null; j++) ch = walker.GetNextSiblingElement(ch);
      if (ch == null) return null;
      e = ch;
    }
    return e;
  }

  static bool B(IUiaElement e, int id) {
    object v = e.GetCachedPropertyValue(id);
    return v is bool ? (bool)v : (v is int ? (int)v != 0 : false);
  }

  static int N(IUiaElement e, int id, int d) {
    object v = e.GetCachedPropertyValue(id);
    return v is int ? (int)v : d;
  }

  static bool PasswordWindow(IntPtr hwnd) {
    if (hwnd == IntPtr.Zero || !IsWindow(hwnd)) return false;
    var cls = new StringBuilder(256);
    GetClassName(hwnd, cls, 256);
    return cls.ToString().ToLowerInvariant().Contains("edit") && (GetWindowLong(hwnd, -16) & 0x20) != 0;
  }

  // One element from its cache. `value` is filled afterwards (ReadValue), never for a password.
  static Dictionary<string, object> Node(IUiaElement e, string path) {
    string role; if (!ROLES.TryGetValue(e.get_CachedControlType(), out role)) role = "Custom";
    string name = e.get_CachedName() ?? "";
    IntPtr hwnd = e.get_CachedNativeWindowHandle();
    bool password = e.get_CachedIsPassword() != 0 || PasswordWindow(hwnd);
    if (password && (role != "Edit" || hwnd != IntPtr.Zero)) name = "";
    var acts = new List<object>();
    bool invoke = B(e, P_HAS_INVOKE), toggle = B(e, P_HAS_TOGGLE), value = B(e, P_HAS_VALUE),
         sel = B(e, P_HAS_SELITEM), expand = B(e, P_HAS_EXPAND), legacy = B(e, P_HAS_LEGACY),
         scroll = B(e, P_HAS_SCROLL);
    string defAction = "";
    if (legacy) { object d = e.GetCachedPropertyValue(P_DEFAULT_ACTION); defAction = d as string ?? ""; }
    if (invoke || (legacy && defAction.Length > 0 && !toggle && !sel)) acts.Add("click");
    if (toggle) acts.Add("toggle");
    if (expand) { acts.Add("expand"); acts.Add("collapse"); }
    if (sel) acts.Add("select");
    if (value && !password && !B(e, P_READONLY)) acts.Add("set_value");
    if (e.get_CachedIsKeyboardFocusable() != 0) { acts.Add("focus"); acts.Add("type"); }
    if (scroll) acts.Add("scroll");
    string state = "";
    if (toggle) { int t = N(e, P_TOGGLE_STATE, -1); state = t == 1 ? "On" : t == 0 ? "Off" : t == 2 ? "Indeterminate" : ""; }
    if (expand) { int x = N(e, P_EXPAND_STATE, -1); state = x == 0 ? "Collapsed" : x == 1 ? "Expanded" : x == 2 ? "PartiallyExpanded" : x == 3 ? "LeafNode" : state; }
    if (sel && B(e, P_SELECTED)) state = "selected";
    URect r = e.get_CachedBoundingRectangle();
    int w = r.right - r.left, h = r.bottom - r.top;
    object rect = null; int cx = 0, cy = 0;
    if (w > 0 && h > 0) { rect = new object[] { r.left, r.top, w, h }; cx = r.left + w / 2; cy = r.top + h / 2; }
    bool offscreen = e.get_CachedIsOffscreen() != 0 || rect == null;
    return new Dictionary<string, object> {
      { "path", path }, { "role", role }, { "name", name }, { "value", null }, { "state", state },
      { "actions", acts }, { "enabled", e.get_CachedIsEnabled() != 0 }, { "offscreen", offscreen },
      { "password", password }, { "x", cx }, { "y", cy }, { "rect", rect }, { "hwnd", hwnd.ToInt64() },
      { "has_value", value } };
  }

  static void ReadValue(IUiaElement e, Dictionary<string, object> n, int limit = 200) {
    if (!(bool)n["has_value"] || (bool)n["password"]) return;
    try {
      object v = e.GetCurrentPropertyValue(P_VALUE);
      string s = v as string;
      if (s != null && s.Length > limit) s = s.Substring(0, limit);
      n["value"] = s;
    } catch (COMException) { }
  }

  static Dictionary<string, object> Tree(long handle, string path, int maxNodes, int maxDepth) {
    var target = Find(handle, path);
    if (target == null) throw new UiaFail("That window or element is gone. List the windows again.");
    IUiaElement root;
    try {
      root = string.IsNullOrEmpty(path) ? uia.ElementFromHandleBuildCache(new IntPtr(handle), crTree)
                                        : target.BuildUpdatedCache(crTree);
    } catch (COMException e) {
      if ((uint)e.ErrorCode != 0x80131505) throw;
      return Slow(handle, path, target, maxNodes, maxDepth);   // a huge window: walk it instead
    }
    var nodes = new List<object>();
    var elems = new List<IUiaElement>();
    bool truncated = false;
    var stack = new Stack<Tuple<IUiaElement, string, int>>();
    stack.Push(Tuple.Create(root, path ?? "", 0));
    while (stack.Count > 0) {
      var it = stack.Pop();
      if (nodes.Count >= maxNodes) { truncated = true; break; }
      var n = Node(it.Item1, it.Item2);
      nodes.Add(n); elems.Add(it.Item1);
      if (it.Item3 >= maxDepth) continue;
      var kids = it.Item1.GetCachedChildren();
      int k = kids == null ? 0 : kids.get_Length();
      for (int j = k - 1; j >= 0; j--)
        stack.Push(Tuple.Create(kids.GetElement(j), it.Item2.Length == 0 ? j.ToString() : it.Item2 + "." + j, it.Item3 + 1));
    }
    for (int i = 0; i < nodes.Count; i++) ReadValue(elems[i], (Dictionary<string, object>)nodes[i]);
    return Done(handle, root, nodes, truncated);
  }

  static Dictionary<string, object> Slow(long handle, string path, IUiaElement target, int maxNodes, int maxDepth) {
    var nodes = new List<object>();
    bool truncated = false;
    var stack = new Stack<Tuple<IUiaElement, string, int>>();
    stack.Push(Tuple.Create(target, path ?? "", 0));
    IUiaElement first = null;
    while (stack.Count > 0) {
      var it = stack.Pop();
      if (nodes.Count >= maxNodes) { truncated = true; break; }
      var c = it.Item1.BuildUpdatedCache(crOne);
      if (first == null) first = c;
      var n = Node(c, it.Item2); ReadValue(c, n); nodes.Add(n);
      if (it.Item3 >= maxDepth) continue;
      var kids = new List<IUiaElement>();
      for (var ch = walker.GetFirstChildElement(it.Item1); ch != null; ch = walker.GetNextSiblingElement(ch)) kids.Add(ch);
      for (int j = kids.Count - 1; j >= 0; j--)
        stack.Push(Tuple.Create(kids[j], it.Item2.Length == 0 ? j.ToString() : it.Item2 + "." + j, it.Item3 + 1));
    }
    return Done(handle, first, nodes, truncated);
  }

  static Dictionary<string, object> Done(long handle, IUiaElement root, List<object> nodes, bool truncated) {
    var win = uia.ElementFromHandleBuildCache(new IntPtr(handle), crOne);
    return new Dictionary<string, object> { { "ok", true }, { "native", true },
      { "window", new Dictionary<string, object> { { "handle", handle }, { "title", win.get_CachedName() ?? "" },
                                                   { "app", App(win.get_CachedProcessId()) } } },
      { "nodes", nodes }, { "truncated", truncated } };
  }

  // ── acting ───────────────────────────────────────────────────────────────
  static T Pattern<T>(IUiaElement e, int id) where T : class {
    object p = e.GetCurrentPattern(id);
    return p == null ? null : p as T;
  }

  static Dictionary<string, object> Act(long handle, string path, string role, string name, string action, string text) {
    var e = Find(handle, path);
    if (e == null) throw new UiaFail("Nothing is at that path any more. Read the window again.");
    var c = e.BuildUpdatedCache(crOne);
    var n = Node(c, path);
    if ((string)n["role"] != role || (string)n["name"] != name)
      throw new UiaFail("The window changed: at " + path + " there is now " + n["role"] + " '" + n["name"] +
                        "', not " + role + " '" + name + "'. Read the window again.");
    if (!(bool)n["enabled"]) throw new UiaFail("That element is disabled.");
    string how = "";
    switch (action) {
      case "click": {
        var inv = Pattern<IUiaInvoke>(e, T_INVOKE);
        if (inv != null) { inv.Invoke(); how = "invoked"; break; }
        var tog = Pattern<IUiaToggle>(e, T_TOGGLE);
        if (tog != null) { tog.Toggle(); how = "toggled"; break; }
        var si = Pattern<IUiaSelectionItem>(e, T_SELITEM);
        if (si != null) { si.Select(); how = "selected"; break; }
        var lg = Pattern<IUiaLegacy>(e, T_LEGACY);
        object d = c.GetCachedPropertyValue(P_DEFAULT_ACTION);
        if (lg != null && !string.IsNullOrEmpty(d as string)) { lg.DoDefaultAction(); how = "did its default action (" + d + ")"; break; }
        // no accessibility action: the caller clicks at the point with real input
        var res = new Dictionary<string, object> { { "ok", false }, { "need_point", true }, { "node", n },
          { "error", (bool)n["offscreen"] ? "It has no click action and is off screen." : "It has no click action." } };
        return res;
      }
      case "toggle": Need(Pattern<IUiaToggle>(e, T_TOGGLE), "toggled").Toggle(); how = "toggled"; break;
      case "expand": Need(Pattern<IUiaExpandCollapse>(e, T_EXPAND), "expanded").Expand(); how = "expanded"; break;
      case "collapse": Need(Pattern<IUiaExpandCollapse>(e, T_EXPAND), "collapsed").Collapse(); how = "collapsed"; break;
      case "select": Need(Pattern<IUiaSelectionItem>(e, T_SELITEM), "selected").Select(); how = "selected"; break;
      case "focus": case "type": case "press":
        if (action == "type" && (bool)n["password"])
          throw new UiaFail("That is a password field. Sign-ins go through the vault, not typing.");
        e.SetFocus(); how = "focused"; break;
      case "set_value": {
        if ((bool)n["password"]) throw new UiaFail("That is a password field. Sign-ins go through the vault, not typing.");
        var v = Pattern<IUiaValue>(e, T_VALUE);
        if (v != null) { v.SetValue(text); how = "value set"; break; }
        var lg = Pattern<IUiaLegacy>(e, T_LEGACY);
        if (lg != null) { lg.SetValue(text); how = "value set"; break; }
        throw new UiaFail("That element has no value to set. Use type instead.");
      }
      case "scroll": {
        string dir = (text ?? "").ToLowerInvariant();
        if (dir == "into_view") { Need(Pattern<IUiaScrollItem>(e, T_SCROLLITEM), "scrolled into view").ScrollIntoView(); how = "scrolled into view"; break; }
        var sc = Need(Pattern<IUiaScroll>(e, T_SCROLL), "scrolled");
        // ScrollAmount: 0 LargeDecrement, 1 SmallDecrement, 2 NoAmount, 3 LargeIncrement, 4 SmallIncrement
        if (dir == "up") sc.Scroll(2, 0); else if (dir == "down") sc.Scroll(2, 3);
        else if (dir == "left") sc.Scroll(0, 2); else if (dir == "right") sc.Scroll(3, 2);
        else throw new UiaFail("scroll needs up, down, left, right or into_view.");
        how = "scrolled " + dir; break;
      }
      default: throw new UiaFail("unknown action");
    }
    if (action != "focus" && action != "type" && action != "press") System.Threading.Thread.Sleep(250);
    Dictionary<string, object> after = null;
    try { var c2 = e.BuildUpdatedCache(crOne); after = Node(c2, path); ReadValue(e, after); } catch (COMException) { }
    return new Dictionary<string, object> { { "ok", true }, { "done", how }, { "after", after }, { "node", n } };
  }

  static T Need<T>(T p, string verb) where T : class {
    if (p == null) throw new UiaFail("That element can't be " + verb + ".");
    return p;
  }

  static Dictionary<string, object> ValueOf(long handle, string path, int limit) {
    var e = Find(handle, path);
    if (e == null) throw new UiaFail("That element is gone. Read the window again.");
    var c = e.BuildUpdatedCache(crOne);
    var n = Node(c, path);
    ReadValue(e, n, Math.Min(limit, 8000));
    return new Dictionary<string, object> { { "ok", true }, { "node", n } };
  }

  static Dictionary<string, object> Focused(int limit) {
    var c = uia.GetFocusedElementBuildCache(crOne);
    if (c == null) return new Dictionary<string, object> { { "ok", true }, { "node", null } };
    var n = Node(c, "");
    ReadValue(c, n, Math.Min(limit, 8000));
    n["pid"] = c.get_CachedProcessId();
    return new Dictionary<string, object> { { "ok", true }, { "node", n } };
  }
}
}
