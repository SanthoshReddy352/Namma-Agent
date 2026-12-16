import { useEffect, useRef, useState } from "react";

// A short numeric code typed into boxes (a card's security code): one box per digit,
// focused by itself, digits only, shown as dots when `secret`. One real input sits on
// top of the boxes, so paste, backspace and screen readers all work as usual.
export default function CodeBoxes({ value, onChange, length = 3, label, secret = false, autoFocus = true, onDone }) {
  const ref = useRef(null);
  const [focused, setFocused] = useState(false);
  useEffect(() => { if (autoFocus) ref.current?.focus(); }, [autoFocus]);
  return (
    <div className="relative inline-flex gap-2" onClick={() => ref.current?.focus()}>
      {Array.from({ length }).map((_, i) => {
        const ch = value[i];
        const current = focused && (i === value.length || (i === length - 1 && value.length === length));
        return (
          <div key={i} aria-hidden="true"
               className={`w-11 h-12 rounded-xl flex items-center justify-center bg-surface-sunken text-xl font-semibold text-fg
                           border ${current ? "border-2 border-brand" : "border-border"}`}>
            {ch == null ? "" : secret ? <span className="w-2.5 h-2.5 rounded-full bg-fg" /> : ch}
          </div>
        );
      })}
      <input ref={ref} aria-label={label} value={value} maxLength={length}
             type={secret ? "password" : "text"} inputMode="numeric" autoComplete="off" spellCheck={false}
             data-1p-ignore data-lpignore="true"
             onFocus={() => setFocused(true)} onBlur={() => setFocused(false)}
             onChange={(e) => onChange(e.target.value.replace(/\D/g, "").slice(0, length))}
             onKeyDown={(e) => { if (e.key === "Enter" && value.length === length) onDone?.(); }}
             className="absolute inset-0 w-full h-full opacity-0 cursor-text" />
    </div>
  );
}
