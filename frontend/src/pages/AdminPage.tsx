import { useEffect, useState } from "react";
import { api, type AuditEntry, type KnowledgeGap, type PipelineStage, type Stats, type TraceDetail, type TraceSummary, type User } from "../api";
import { useAuth } from "../auth";
import { CloseIcon, RefreshIcon } from "../components/Icons";
import { SkeletonRows, Toasts, useToasts } from "../components/Toast";
import { useSlowFlag, WakingNotice } from "../components/SlowNotice";

function Score({ value }: { value: number | null }) {
  if (value === null || value === undefined)
    return <span className="text-xs text-slate-400" title="Evaluation has not run for this answer yet">Not evaluated</span>;
  const label = value >= 0.75 ? "good" : value >= 0.5 ? "ok" : "poor";
  const color = value >= 0.75 ? "bg-emerald-500" : value >= 0.5 ? "bg-amber-500" : "bg-red-500";
  const text = value >= 0.75 ? "text-emerald-700 dark:text-emerald-300" : value >= 0.5 ? "text-amber-700 dark:text-amber-300" : "text-red-700 dark:text-red-300";
  return (
    <span className="inline-flex items-center gap-1.5" title={`${label} (${value.toFixed(2)} of 1)`}>
      <span className="h-1.5 w-10 overflow-hidden rounded bg-slate-200 dark:bg-slate-700">
        <span className={`block h-full ${color}`} style={{ width: `${Math.round(value * 100)}%` }} />
      </span>
      <span className={`font-medium tabular-nums ${text}`}>{value.toFixed(2)}</span>
      <span className="sr-only">{label}</span>
    </span>
  );
}

const METRIC_HELP: Record<string, string> = {
  "Faith.": "Faithfulness: are the answer's claims supported by the retrieved chunks?",
  "Relev.": "Answer relevancy: does the answer actually address the question?",
  "Prec.": "Context precision: how much of the retrieved context was relevant?",
  "Recall": "Context recall: did retrieval find everything needed to answer?",
};

function StatCard({ label, value, hint }: { label: string; value: string | number; hint?: string }) {
  return (
    <div className="rounded-2xl border border-lavender-3/80 bg-white p-5 shadow-sm shadow-brand/5 transition hover:-translate-y-0.5 hover:shadow-md hover:shadow-brand/10 dark:border-white/10 dark:bg-[#1d1147]">
      <div className="text-[11px] font-semibold uppercase tracking-wider text-slate-500">{label}</div>
      <div className="mt-1.5 text-[26px] font-bold leading-none tabular-nums">{value}</div>
      {hint && <div className="mt-1.5 text-xs leading-relaxed text-slate-500">{hint}</div>}
    </div>
  );
}

function PipelineView({ pipeline }: { pipeline: NonNullable<TraceDetail["pipeline"]> }) {
  const stages: [string, PipelineStage][] = [
    ["Vector search", pipeline.vector],
    ["BM25 keyword", pipeline.bm25],
    ["RRF fusion", pipeline.fusion],
    ["Rerank", pipeline.rerank],
    ["Final context", pipeline.final],
  ];
  const maxMs = Math.max(1, ...stages.map(([, st]) => st.latency_ms));
  return (
    <div>
      <h3 className="mb-2 font-semibold">Retrieval pipeline</h3>
      <div className="space-y-2">
        {stages.map(([label, st]) => (
          <div key={label} className="rounded-xl border border-slate-200 p-3 dark:border-white/10">
            <div className="mb-1 flex items-center justify-between text-xs">
              <span className="font-medium">{label}</span>
              <span className="text-slate-500">{st.hits.length} hits · {st.latency_ms.toFixed(1)} ms</span>
            </div>
            <div className="h-1.5 overflow-hidden rounded bg-slate-100 dark:bg-white/10">
              <div className="h-full rounded bg-brand" style={{ width: `${Math.max(2, (st.latency_ms / maxMs) * 100)}%` }} />
            </div>
            {st.hits.length > 0 && (
              <div className="mt-1.5 flex flex-wrap gap-1">
                {st.hits.slice(0, 8).map((h) => (
                  <span key={h.chunk_id} className="rounded bg-slate-100 px-1.5 py-0.5 text-[11px] text-slate-600 dark:bg-white/10 dark:text-slate-300">
                    {h.chunk_id} · {h.score.toFixed(3)}
                  </span>
                ))}
                {st.hits.length > 8 && <span className="text-[11px] text-slate-400">+{st.hits.length - 8} more</span>}
              </div>
            )}
          </div>
        ))}
      </div>
    </div>
  );
}

export default function AdminPage() {
  const { user: me } = useAuth();
  const [tab, setTab] = useState<"traces" | "users" | "gaps" | "audit">("traces");
  const [stats, setStats] = useState<Stats | null>(null);
  const [traces, setTraces] = useState<TraceSummary[]>([]);
  const [users, setUsers] = useState<User[]>([]);
  const [detail, setDetail] = useState<TraceDetail | null>(null);
  const [error, setError] = useState("");
  const [refreshing, setRefreshing] = useState(false);
  const [lastUpdated, setLastUpdated] = useState<Date | null>(null);
  const [pendingUser, setPendingUser] = useState<number | null>(null);
  const [gaps, setGaps] = useState<KnowledgeGap[]>([]);
  const [traceFilter, setTraceFilter] = useState("");
  const [onlyLowFaith, setOnlyLowFaith] = useState(false);
  const [onlySlow, setOnlySlow] = useState(false);
  const [initialLoading, setInitialLoading] = useState(true);
  const slow = useSlowFlag(initialLoading);
  const { toasts, toast } = useToasts();
  const [audit, setAudit] = useState<AuditEntry[]>([]);

  const load = async () => {
    setRefreshing(true);
    setError("");
    // allSettled: each section updates independently, so one failing
    // endpoint doesn't leave the whole dashboard stale.
    const [s, t, u, g, a] = await Promise.allSettled([api.stats(), api.traces(), api.users(), api.unanswered(), api.audit()]);
    const failures: string[] = [];
    if (s.status === "fulfilled") setStats(s.value);
    else failures.push(`stats (${(s.reason as Error).message})`);
    if (t.status === "fulfilled") setTraces(t.value);
    else failures.push(`traces (${(t.reason as Error).message})`);
    if (u.status === "fulfilled") setUsers(u.value);
    else failures.push(`users (${(u.reason as Error).message})`);
    if (g.status === "fulfilled") setGaps(g.value.gaps);
    else failures.push(`knowledge gaps (${(g.reason as Error).message})`);
    if (a.status === "fulfilled") setAudit(a.value);
    else failures.push(`audit log (${(a.reason as Error).message})`);
    if (failures.length) setError(`Could not refresh: ${failures.join(", ")}`);
    else {
      setLastUpdated(new Date());
      if (!initialLoading) toast("ok", "Dashboard refreshed");
    }
    setInitialLoading(false);
    setRefreshing(false);
  };
  useEffect(() => {
    void load();
  }, []);

  const toggleUser = async (u: User, change: Partial<Pick<User, "role" | "is_active">>) => {
    if (pendingUser !== null) return;
    setPendingUser(u.id);
    try {
      await api.updateUser(u.id, change);
      await load();
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setPendingUser(null);
    }
  };

  const openTrace = (id: string) =>
    api.trace(id).then(setDetail).catch((e) => setError(`Could not load trace: ${(e as Error).message}`));

  const fmt = (v: number | null | undefined, digits = 2) => (v === null || v === undefined ? "–" : v.toFixed(digits));

  return (
    <div className="h-full overflow-y-auto bg-lavender/60 dark:bg-transparent">
      <div className="mx-auto max-w-6xl space-y-6 p-4 sm:p-6">
        <div className="fade-up">
          <div className="flex flex-wrap items-center justify-between gap-4">
          <div className="max-w-xl">
            <h1 className="text-2xl font-bold tracking-tight sm:text-[28px]">Admin dashboard</h1>
            <p className="mt-1 text-sm leading-relaxed text-slate-500 dark:text-slate-400">
              Your traces, answer quality and user access. Private workspaces are owner-only —
              you see counts and storage, never their documents or questions.
            </p>
          </div>
          <div className="flex items-center gap-3">
            {lastUpdated && (
              <span className="text-xs text-slate-500 dark:text-slate-400">
                Updated {lastUpdated.toLocaleTimeString()}
              </span>
            )}
            <button
              onClick={load}
              disabled={refreshing}
              className="flex items-center gap-2 rounded-lg border border-lavender-3 bg-white px-4 py-2 text-sm font-medium shadow-sm transition hover:border-brand/50 hover:text-brand disabled:cursor-not-allowed disabled:opacity-60 dark:border-white/15 dark:bg-[#1d1147]"
            >
              <RefreshIcon width={16} height={16} className={refreshing ? "animate-spin" : ""} />
              {refreshing ? "Refreshing…" : "Refresh"}
            </button>
          </div>
          </div>
        </div>
        {error && <div className="rounded-lg bg-red-50 px-4 py-2.5 text-sm text-red-700 dark:bg-red-950/50 dark:text-red-300">{error}</div>}
        {initialLoading && slow && <WakingNotice />}

        {stats && (
          <div className="grid grid-cols-2 gap-3 md:grid-cols-5">
            <StatCard label="Queries" value={stats.queries} hint={`${stats.conversations} conversations`} />
            <StatCard label="Documents" value={stats.documents_indexed} hint={`${stats.documents} total · ${stats.documents_failed} failed · ${stats.private_documents} private / ${stats.shared_documents} shared`} />
            <StatCard label="Avg faithfulness" value={fmt(stats.avg_faithfulness)} hint={`relevancy ${fmt(stats.avg_answer_relevancy)}`} />
            <StatCard label="Avg latency" value={stats.avg_latency_ms ? `${(stats.avg_latency_ms / 1000).toFixed(1)}s` : "–"} hint={`${stats.users} users`} />
            <StatCard label="Satisfaction" value={stats.satisfaction_pct !== null ? `${stats.satisfaction_pct}%` : "–"} hint={`${stats.feedback_up} 👍 · ${stats.feedback_down} 👎`} />
          </div>
        )}

        <div className="flex max-w-full gap-5 overflow-x-auto border-b border-lavender-3 dark:border-white/15" role="tablist" aria-label="Admin sections">
          {(["traces", "users", "gaps", "audit"] as const).map((t) => (
            <button
              key={t}
              role="tab"
              aria-selected={tab === t}
              onClick={() => setTab(t)}
              className={`-mb-px border-b-2 px-1 pb-2.5 text-sm font-medium capitalize transition ${
                tab === t
                  ? "border-brand text-brand dark:border-[#b7a6ff] dark:text-[#c9bcff]"
                  : "border-transparent text-slate-500 hover:text-brand dark:text-slate-400 dark:hover:text-white"
              }`}
            >
              {t}
            </button>
          ))}
        </div>

        {tab === "gaps" ? (
          <GapsTable gaps={gaps} onOpen={openTrace} />
        ) : tab === "audit" ? (
          <AuditTable rows={audit} />
        ) : tab === "traces" ? (
          <div className="space-y-3">
            <div className="flex flex-wrap items-center gap-3">
              <input
                value={traceFilter}
                onChange={(e) => setTraceFilter(e.target.value)}
                placeholder="Search questions…"
                aria-label="Search traces"
                className="w-56 rounded-lg border border-lavender-3 bg-white px-3 py-2 text-sm outline-none transition focus:border-brand focus:ring-4 focus:ring-brand/15 dark:border-white/15 dark:bg-[#1d1147]"
              />
              <label className="flex items-center gap-1.5 text-sm text-slate-600 dark:text-slate-300">
                <input type="checkbox" checked={onlyLowFaith} onChange={(e) => setOnlyLowFaith(e.target.checked)} />
                Low faithfulness (&lt; 0.5)
              </label>
              <label className="flex items-center gap-1.5 text-sm text-slate-600 dark:text-slate-300">
                <input type="checkbox" checked={onlySlow} onChange={(e) => setOnlySlow(e.target.checked)} />
                Slow (&gt; 5s)
              </label>
            </div>
          <div className="overflow-x-auto rounded-2xl border border-lavender-3/80 bg-white shadow-sm shadow-brand/5 dark:border-white/10 dark:bg-[#1d1147]">
            <table className="w-full text-sm">
              <thead className="bg-lavender text-left text-xs uppercase tracking-wide text-slate-600 dark:bg-brand/25 dark:text-slate-300">
                <tr>
                  <th className="px-4 py-3 font-medium">Question</th>
                  <th className="px-3 py-3 font-medium" title={METRIC_HELP["Faith."]}>Faith.</th>
                  <th className="px-3 py-3 font-medium" title={METRIC_HELP["Relev."]}>Relev.</th>
                  <th className="px-3 py-3 font-medium" title={METRIC_HELP["Prec."]}>Prec.</th>
                  <th className="px-3 py-3 font-medium" title={METRIC_HELP["Recall"]}>Recall</th>
                  <th className="px-3 py-3 font-medium">Retries</th>
                  <th className="px-3 py-3 font-medium">Latency</th>
                  <th className="px-3 py-3 font-medium">User</th>
                  <th className="px-3 py-3 font-medium">When</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-100 dark:divide-white/10">
                {initialLoading ? (
                  <tr><td colSpan={9}><SkeletonRows /></td></tr>
                ) : traces.length === 0 && (
                  <tr>
                    <td colSpan={9} className="px-4 py-10 text-center text-slate-500">
                      No queries from your account yet. Other users' questions are private and are
                      not shown here.
                    </td>
                  </tr>
                )}
                {traces
                  .filter((t) => t.query.toLowerCase().includes(traceFilter.toLowerCase()))
                  .filter((t) => !onlyLowFaith || (t.faithfulness_score !== null && t.faithfulness_score < 0.5))
                  .filter((t) => !onlySlow || (t.latency_ms !== null && t.latency_ms > 5000))
                  .map((t) => (
                  <tr key={t.id} onClick={() => openTrace(t.id)} className="cursor-pointer hover:bg-slate-50 dark:hover:bg-white/5">
                    <td className="max-w-xs truncate px-4 py-3 font-medium">{t.query}</td>
                    <td className="px-3 py-3"><Score value={t.faithfulness_score} /></td>
                    <td className="px-3 py-3"><Score value={t.answer_relevancy_score} /></td>
                    <td className="px-3 py-3"><Score value={t.context_precision_score} /></td>
                    <td className="px-3 py-3"><Score value={t.context_recall_score} /></td>
                    <td className="px-3 py-3 tabular-nums">{t.retry_count}</td>
                    <td className="px-3 py-3 tabular-nums text-slate-500">
                      {t.latency_ms ? `${(t.latency_ms / 1000).toFixed(1)}s` : "–"}
                      {t.latency_ms !== null && t.latency_ms > 5000 && (
                        <span className="ml-1.5 rounded-full bg-amber-100 px-1.5 py-0.5 text-[10px] font-semibold text-amber-800 dark:bg-amber-500/15 dark:text-amber-300">slow</span>
                      )}
                    </td>
                    <td className="max-w-[10rem] truncate px-3 py-3 text-slate-500">{t.user_email ?? "–"}</td>
                    <td className="whitespace-nowrap px-3 py-3 text-slate-500">{new Date(t.timestamp).toLocaleString()}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          </div>
        ) : (
          <div className="overflow-x-auto rounded-2xl border border-lavender-3/80 bg-white shadow-sm shadow-brand/5 dark:border-white/10 dark:bg-[#1d1147]">
            <table className="w-full text-sm">
              <thead className="bg-lavender text-left text-xs uppercase tracking-wide text-slate-600 dark:bg-brand/25 dark:text-slate-300">
                <tr>
                  <th className="px-4 py-3 font-medium">User</th>
                  <th className="px-4 py-3 font-medium">Role</th>
                  <th className="px-4 py-3 font-medium">Status</th>
                  <th className="px-4 py-3 font-medium">Joined</th>
                  <th className="px-4 py-3" />
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-100 dark:divide-white/10">
                {users.map((u) => (
                  <tr key={u.id}>
                    <td className="px-4 py-3">
                      <div className="font-medium">{u.full_name || u.email}</div>
                      <div className="text-xs text-slate-500">{u.email}</div>
                    </td>
                    <td className="px-4 py-3 capitalize">{u.role}</td>
                    <td className="px-4 py-3">{u.is_active ? "Active" : <span className="text-red-600">Disabled</span>}</td>
                    <td className="px-4 py-3 text-slate-500">{new Date(u.created_at).toLocaleDateString()}</td>
                    <td className="space-x-2 whitespace-nowrap px-4 py-3 text-right">
                      {u.id !== me?.id && (
                        <>
                          <button onClick={() => toggleUser(u, { role: u.role === "admin" ? "user" : "admin" })} disabled={pendingUser !== null} className="rounded-md border border-slate-200 px-2.5 py-1 text-xs hover:bg-slate-50 disabled:cursor-not-allowed disabled:opacity-40 dark:border-white/15 dark:hover:bg-white/10">
                            Make {u.role === "admin" ? "user" : "admin"}
                          </button>
                          <button onClick={() => toggleUser(u, { is_active: !u.is_active })} disabled={pendingUser !== null} className="rounded-md border border-slate-200 px-2.5 py-1 text-xs hover:bg-slate-50 disabled:cursor-not-allowed disabled:opacity-40 dark:border-white/15 dark:hover:bg-white/10">
                            {u.is_active ? "Disable" : "Enable"}
                          </button>
                        </>
                      )}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </div>

      <Toasts toasts={toasts} />
      {detail && (
        <div className="fixed inset-0 z-40 flex justify-end bg-slate-900/40" onClick={() => setDetail(null)}>
          <div className="panel-in flex h-full w-full max-w-2xl flex-col bg-white shadow-2xl sm:rounded-l-3xl dark:bg-[#1d1147]" onClick={(e) => e.stopPropagation()}>
            <div className="flex items-start justify-between gap-4 border-b border-lavender-2 bg-lavender p-5 dark:border-white/10 dark:bg-brand/20">
              <div className="min-w-0">
                <div className="text-xs font-medium uppercase tracking-wide text-slate-500">Trace</div>
                <div className="font-semibold">{detail.query}</div>
                {detail.rewritten_query && <div className="mt-1 text-xs text-slate-500">Rewritten: {detail.rewritten_query}</div>}
              </div>
              <button onClick={() => setDetail(null)} className="rounded-lg p-1.5 hover:bg-slate-100 dark:hover:bg-white/10" aria-label="Close">
                <CloseIcon />
              </button>
            </div>
            <div className="nice-scroll flex-1 space-y-5 overflow-y-auto p-5 text-sm">
              <div className="grid grid-cols-4 gap-2 text-center">
                {[
                  ["Faithfulness", detail.faithfulness_score],
                  ["Relevancy", detail.answer_relevancy_score],
                  ["Precision", detail.context_precision_score],
                  ["Recall", detail.context_recall_score],
                ].map(([label, v]) => (
                  <div key={label as string} className="rounded-xl bg-slate-50 p-3 dark:bg-white/5">
                    <div className="text-[11px] uppercase tracking-wide text-slate-500">{label}</div>
                    <div className="text-lg"><Score value={v as number | null} /></div>
                  </div>
                ))}
              </div>
              {detail.evaluation_reasoning && <p className="rounded-lg bg-slate-50 p-3 text-slate-600 dark:bg-white/5 dark:text-slate-300">{detail.evaluation_reasoning}</p>}
              <div>
                <h3 className="mb-2 font-semibold">Answer</h3>
                <p className="whitespace-pre-wrap leading-relaxed text-slate-700 dark:text-slate-300">{detail.generated_answer}</p>
                <p className="mt-2 text-xs text-slate-500">
                  Model {detail.model_name ?? "–"} · {detail.retry_count} retries · {detail.latency_ms ?? "–"} ms
                </p>
              </div>
              {detail.feedback && (detail.feedback.up + detail.feedback.down > 0) && (
                <p className="text-xs text-slate-500">
                  Feedback: {detail.feedback.up} 👍 · {detail.feedback.down} 👎
                  {detail.feedback.reasons.length > 0 && <> — “{detail.feedback.reasons.join("”; “")}”</>}
                </p>
              )}
              {detail.pipeline && <PipelineView pipeline={detail.pipeline} />}
              <div>
                <h3 className="mb-2 font-semibold">Retrieved chunks ({detail.chunks.length})</h3>
                <div className="space-y-2">
                  {detail.chunks.map((c) => (
                    <div key={c.chunk_id} className={`rounded-xl border p-3 ${c.is_reranked ? "border-lavender-3 bg-lavender/50 dark:border-brand/30 dark:bg-brand/10" : "border-slate-200 dark:border-white/10"}`}>
                      <div className="mb-1 flex items-center justify-between text-xs text-slate-500">
                        <span className="truncate font-medium text-slate-700 dark:text-slate-300">{c.document_name} · p.{c.page_number}</span>
                        <span className="shrink-0">{c.is_reranked ? "used in answer · " : ""}score {c.rank_score.toFixed(3)}</span>
                      </div>
                      <p className="line-clamp-4 text-slate-600 dark:text-slate-400">{c.text}</p>
                    </div>
                  ))}
                </div>
              </div>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}

function GapsTable({ gaps, onOpen }: { gaps: KnowledgeGap[]; onOpen: (id: string) => void }) {
  return (
    <div className="overflow-x-auto rounded-2xl border border-lavender-3/80 bg-white shadow-sm shadow-brand/5 dark:border-white/10 dark:bg-[#1d1147]">
      <table className="w-full text-sm">
        <thead className="bg-lavender text-left text-xs uppercase tracking-wide text-slate-600 dark:bg-brand/25 dark:text-slate-300">
          <tr>
            <th className="px-4 py-3 font-medium">Unanswered question</th>
            <th className="px-3 py-3 font-medium">Times asked</th>
            <th className="px-3 py-3 font-medium">Why</th>
            <th className="px-3 py-3 font-medium">Last asked</th>
          </tr>
        </thead>
        <tbody className="divide-y divide-slate-100 dark:divide-white/10">
          {gaps.length === 0 && (
            <tr><td colSpan={4} className="px-4 py-10 text-center text-slate-500">No knowledge gaps detected. 🎉</td></tr>
          )}
          {gaps.map((g) => (
            <tr key={g.example_trace_id} onClick={() => onOpen(g.example_trace_id)} className="cursor-pointer hover:bg-slate-50 dark:hover:bg-white/5">
              <td className="max-w-md truncate px-4 py-3 font-medium">{g.question}</td>
              <td className="px-3 py-3 tabular-nums">{g.count}</td>
              <td className="px-3 py-3 text-slate-500">{Object.entries(g.reasons).map(([r, n]) => `${r.replaceAll("_", " ")} ×${n}`).join(", ")}</td>
              <td className="whitespace-nowrap px-3 py-3 text-slate-500">{new Date(g.last_asked).toLocaleString()}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

function AuditTable({ rows }: { rows: AuditEntry[] }) {
  return (
    <div className="overflow-x-auto rounded-2xl border border-lavender-3/80 bg-white shadow-sm shadow-brand/5 dark:border-white/10 dark:bg-[#1d1147]">
      <table className="w-full text-sm">
        <thead className="bg-lavender text-left text-xs uppercase tracking-wide text-slate-600 dark:bg-brand/25 dark:text-slate-300">
          <tr>
            <th className="px-4 py-3 font-medium">When</th>
            <th className="px-3 py-3 font-medium">User</th>
            <th className="px-3 py-3 font-medium">Action</th>
            <th className="px-3 py-3 font-medium">Target</th>
            <th className="px-3 py-3 font-medium">Details</th>
          </tr>
        </thead>
        <tbody className="divide-y divide-slate-100 dark:divide-white/10">
          {rows.length === 0 && (
            <tr><td colSpan={5} className="px-4 py-10 text-center text-slate-500">No audit entries yet.</td></tr>
          )}
          {rows.map((r) => (
            <tr key={r.id}>
              <td className="whitespace-nowrap px-4 py-3 text-slate-500">{new Date(r.created_at).toLocaleString()}</td>
              <td className="px-3 py-3">{r.user_email || "–"}</td>
              <td className="px-3 py-3 font-medium">{r.action}</td>
              <td className="px-3 py-3 text-slate-500">{r.target_type} {r.target_id}</td>
              <td className="max-w-xs truncate px-3 py-3 text-slate-500">{r.details}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
