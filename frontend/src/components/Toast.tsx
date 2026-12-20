import { useCallback, useRef, useState } from "react";

export interface Toast {
  id: number;
  kind: "ok" | "err";
  text: string;
}

/** Tiny toast system: const { toasts, toast } = useToasts(); render <Toasts toasts={toasts} /> */
export function useToasts() {
  const [toasts, setToasts] = useState<Toast[]>([]);
  const nextId = useRef(1);
  const toast = useCallback((kind: "ok" | "err", text: string) => {
    const id = nextId.current++;
    setToasts((prev) => [...prev.slice(-3), { id, kind, text }]);
    setTimeout(() => setToasts((prev) => prev.filter((t) => t.id !== id)), 4500);
  }, []);
  return { toasts, toast };
}

export function Toasts({ toasts }: { toasts: Toast[] }) {
  return (
    <div className="pointer-events-none fixed bottom-20 right-4 z-50 space-y-2 sm:bottom-4" aria-live="polite">
      {toasts.map((t) => (
        <div
          key={t.id}
          className={`fade-up max-w-sm rounded-2xl px-4 py-3 text-sm font-medium shadow-xl ${
            t.kind === "ok"
              ? "bg-emerald-600 text-white shadow-emerald-600/25"
              : "bg-red-600 text-white shadow-red-600/25"
          }`}
        >
          {t.text}
        </div>
      ))}
    </div>
  );
}

export function SkeletonRows({ rows = 5 }: { rows?: number }) {
  return (
    <div className="space-y-2 p-4" aria-label="Loading">
      {Array.from({ length: rows }).map((_, i) => (
        <div key={i} className="h-10 animate-pulse rounded-xl bg-slate-200/70 dark:bg-white/10" />
      ))}
    </div>
  );
}
