import { useEffect, useState } from "react";

/** True once `active` has been true for `delayMs` — for "still loading" UI. */
export function useSlowFlag(active: boolean, delayMs = 4000): boolean {
  const [slow, setSlow] = useState(false);
  useEffect(() => {
    if (!active) {
      setSlow(false);
      return;
    }
    const t = setTimeout(() => setSlow(true), delayMs);
    return () => clearTimeout(t);
  }, [active, delayMs]);
  return slow;
}

/**
 * Friendly explanation for slow first loads. The free demo sleeps when
 * idle and takes about a minute to wake; without this, a waking server
 * looks exactly like a broken app.
 */
export function WakingNotice({ className = "" }: { className?: string }) {
  return (
    <div
      role="status"
      className={`rounded-2xl border border-amber-200 bg-amber-50 px-4 py-3 text-sm text-amber-800 dark:border-amber-500/25 dark:bg-amber-500/10 dark:text-amber-200 ${className}`}
    >
      Still loading — the free demo server may be waking up (it sleeps when idle and can take
      about a minute). Nothing is broken; please give it a moment.
    </div>
  );
}
