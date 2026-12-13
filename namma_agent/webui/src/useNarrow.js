// True while the window is narrower than `px` (Tailwind's `sm` by default).
// Used where a layout must change shape on phones and split screens, not just
// shrink: e.g. Settings swaps its section list for a picker.
import { useEffect, useState } from "react";

export function useNarrow(px = 640) {
  const query = `(max-width: ${px - 1}px)`;
  const get = () => (typeof window !== "undefined" && !!window.matchMedia?.(query).matches);
  const [narrow, setNarrow] = useState(get);
  useEffect(() => {
    const mq = window.matchMedia?.(query);
    if (!mq) return undefined;
    const on = () => setNarrow(mq.matches);
    on();
    mq.addEventListener?.("change", on);
    return () => mq.removeEventListener?.("change", on);
  }, [query]);
  return narrow;
}
