// Found live: typing in the shortcut box only typed letters, and its buttons looked
// clickable while disabled. A key press in the box → an Electron accelerator ("Ctrl+Shift+D").

const NAMED = {
  " ": "Space", Spacebar: "Space", ArrowUp: "Up", ArrowDown: "Down", ArrowLeft: "Left", ArrowRight: "Right",
  Enter: "Enter", Tab: "Tab", Backspace: "Backspace", Delete: "Delete", Insert: "Insert", Home: "Home",
  End: "End", PageUp: "PageUp", PageDown: "PageDown", "+": "Plus",
};
const MODIFIERS = new Set(["Control", "Shift", "Alt", "Meta", "AltGraph", "OS"]);

/** A keydown → { accelerator } when it's a usable chord, { pending: "Ctrl+Shift+…" } while only
 * modifiers are down, or { cancel: true } for a bare Esc. A chord needs Ctrl or Alt (or a function key). */
export function keyEventToAccelerator(e) {
  const key = e?.key || "";
  const mods = [];
  if (e.ctrlKey) mods.push("Ctrl");
  if (e.altKey) mods.push("Alt");
  if (e.shiftKey) mods.push("Shift");
  if (e.metaKey) mods.push("Super");
  if (MODIFIERS.has(key)) return { pending: mods.length ? `${mods.join("+")}+…` : "" };
  if (key === "Escape" && !mods.length) return { cancel: true };
  let name = NAMED[key];
  if (!name && /^F([1-9]|1[0-9]|2[0-4])$/.test(key)) name = key;
  if (!name && e.code && /^Key[A-Z]$/.test(e.code)) name = e.code.slice(3);      // layout-proof letters
  if (!name && e.code && /^Digit[0-9]$/.test(e.code)) name = e.code.slice(5);
  if (!name && key.length === 1) name = key.toUpperCase();
  if (!name) return { pending: "" };
  const fkey = /^F\d+$/.test(name);
  if (!fkey && !e.ctrlKey && !e.altKey && !e.metaKey) {
    return { error: "Use Ctrl or Alt with a key (Shift alone isn't enough)." };
  }
  return { accelerator: [...mods, name].join("+") };
}
