import { useCallback, useEffect, useRef, useState, type KeyboardEvent } from "react";
import ReactMarkdown from "react-markdown";
import { api, streamChat, type ChatMessage, type Citation, type Conversation, type DocumentItem } from "../api";
import { Toasts, useToasts } from "../components/Toast";
import { useAuth } from "../auth";
import { ChatIcon, DocIcon, CloseIcon, HistoryIcon, PlusIcon, SearchIcon, SendIcon, ShieldIcon, StopIcon, TrashIcon } from "../components/Icons";
import { SkeletonRows } from "../components/Toast";
import { useSlowFlag, WakingNotice } from "../components/SlowNotice";

// Shown only when no indexed documents are visible to this user; once
// documents exist, suggestions are derived from those (scoped) documents.
const SUGGESTIONS = [
  "Summarise the key points of my documents",
  "What are the main topics covered in my documents?",
];

function linkCitations(text: string): string {
  // Turn [1] / [2][3] into citation chips, deduped within each sentence so
  // "[1] ... [1]" shows one badge per source per sentence.
  return text
    .split(/(?<=[.!?])\s+/)
    .map((sentence) => {
      const seen = new Set<string>();
      return sentence.replace(/\[(\d{1,2})\](?!\()/g, (_m, n: string) => {
        if (seen.has(n)) return "";
        seen.add(n);
        return `[${n}](#cite-${n})`;
      });
    })
    .join(" ");
}

const ABSTENTION = /couldn'?t find|not in the documents|no information/i;

function Answer({ msg, onCite }: { msg: ChatMessage; onCite: (c: Citation) => void }) {
  return (
    <div className="prose-answer text-[15px] leading-relaxed">
      <ReactMarkdown
        components={{
          a: ({ href, children }) => {
            const m = href?.match(/^#cite-(\d+)$/);
            if (m) {
              const c = msg.citations.find((x) => x.index === Number(m[1]));
              return (
                <span className="group relative inline-block">
                  <button
                    onClick={() => c && onCite(c)}
                    disabled={!c}
                    aria-label={c ? `Source ${m[1]}: ${c.document_name}, page ${c.page_number}` : `Source ${m[1]}`}
                    className="mx-0.5 inline-flex h-5 min-w-5 items-center justify-center rounded-md bg-lavender-2 px-1 align-text-top text-[11px] font-semibold text-brand hover:bg-lavender-3 dark:bg-brand/30 dark:text-[#c9bcff] dark:hover:bg-brand/40"
                  >
                    {m[1]}
                  </button>
                  {c && (
                    <span className="pointer-events-none absolute bottom-full left-1/2 z-20 mb-1 hidden w-64 -translate-x-1/2 rounded-xl border border-slate-200 bg-white p-3 text-left text-xs font-normal text-slate-600 shadow-xl group-hover:block dark:border-white/15 dark:bg-[#1d1147] dark:text-slate-300">
                      <span className="mb-1 block font-semibold text-slate-800 dark:text-slate-100">
                        {c.document_name} · p.{c.page_number}
                      </span>
                      {c.snippet.slice(0, 220)}…
                    </span>
                  )}
                </span>
              );
            }
            return (
              <a href={href} target="_blank" rel="noreferrer" className="text-brand underline dark:text-[#b7a6ff]">
                {children}
              </a>
            );
          },
        }}
      >
        {linkCitations(msg.content)}
      </ReactMarkdown>
    </div>
  );
}

function FeedbackButtons({ msg, onShowSources }: { msg: ChatMessage; onShowSources: () => void }) {
  const [rating, setRating] = useState<"up" | "down" | null>(msg.feedback ?? null);
  const [reason, setReason] = useState("");
  const [showReason, setShowReason] = useState(false);
  const [note, setNote] = useState("");
  if (!msg.trace_id || msg.streaming) return null;
  const submit = async (r: "up" | "down", why?: string) => {
    try {
      await api.feedback(msg.trace_id!, r, why);
      setRating(r);
      setShowReason(false);
      setNote("Thanks for the feedback");
    } catch (e) {
      setNote((e as Error).message);
    }
  };
  const btn = (active: boolean) =>
    `rounded-md border px-2 py-1 text-xs transition ${active
      ? "border-brand bg-lavender text-brand dark:bg-brand/25 dark:text-[#c9bcff]"
      : "border-slate-200 text-slate-500 hover:border-[#c9bcff] dark:border-white/15"}`;
  return (
    <div className="mt-3">
      <div className="flex items-center gap-2">
        <button className={btn(false)} onClick={() => { void navigator.clipboard.writeText(msg.content); setNote("Copied"); }} title="Copy answer">Copy</button>
        {msg.citations.length > 0 && (
          <button className={btn(false)} onClick={onShowSources} title="Show sources">Show sources</button>
        )}
        <span className="text-xs text-slate-400">Was this helpful?</span>
        <button className={btn(rating === "up")} onClick={() => submit("up")} title="Helpful">👍</button>
        <button className={btn(rating === "down")} onClick={() => setShowReason(true)} title="Not helpful">👎</button>
        {note && <span className="text-xs text-slate-400">{note}</span>}
      </div>
      {showReason && (
        <div className="mt-2 flex max-w-md gap-2">
          <input
            value={reason}
            onChange={(e) => setReason(e.target.value)}
            placeholder="What was wrong? (optional)"
            maxLength={1000}
            className="flex-1 rounded-lg border border-slate-300 px-2.5 py-1.5 text-sm outline-none focus:border-brand dark:border-white/15 dark:bg-[#1d1147]"
          />
          <button className={btn(false)} onClick={() => submit("down", reason || undefined)}>Send</button>
        </div>
      )}
    </div>
  );
}

export default function ChatPage() {
  const [conversations, setConversations] = useState<Conversation[]>([]);
  const [activeId, setActiveId] = useState<number | null>(null);
  const [messages, setMessages] = useState<ChatMessage[]>([]);
  const [input, setInput] = useState("");
  const [busy, setBusy] = useState(false);
  const [source, setSource] = useState<Citation | null>(null);
  const [error, setError] = useState("");
  const [takingLong, setTakingLong] = useState(false);
  const [stage, setStage] = useState<"searching" | "reranking" | "writing" | null>(null);
  const [docs, setDocs] = useState<DocumentItem[]>([]);
  const [convLoading, setConvLoading] = useState(true);
  const [hasMoreConvs, setHasMoreConvs] = useState(false);
  const [loadingMore, setLoadingMore] = useState(false);
  const [drawerOpen, setDrawerOpen] = useState(false);
  const [convSearch, setConvSearch] = useState("");
  const convSlow = useSlowFlag(convLoading);
  const { toasts, toast } = useToasts();
  const { user } = useAuth();
  const abortRef = useRef<AbortController | null>(null);
  const bottomRef = useRef<HTMLDivElement>(null);

  // History is paginated (newest page first, older on demand) so opening
  // chat stays fast however long the history grows.
  const CONV_PAGE = 30;
  const loadConversations = useCallback(
    () =>
      api
        .conversations(CONV_PAGE, 0)
        .then((rows) => {
          setConversations(rows);
          setHasMoreConvs(rows.length === CONV_PAGE);
        })
        .catch((e) => setError(`Could not load conversations: ${(e as Error).message}`))
        .finally(() => setConvLoading(false)),
    [],
  );
  const loadMoreConversations = async () => {
    if (loadingMore) return;
    setLoadingMore(true);
    try {
      const rows = await api.conversations(CONV_PAGE, conversations.length);
      setConversations((prev) => {
        const seen = new Set(prev.map((c) => c.id));
        return [...prev, ...rows.filter((c) => !seen.has(c.id))];
      });
      setHasMoreConvs(rows.length === CONV_PAGE);
    } catch (e) {
      setError(`Could not load older conversations: ${(e as Error).message}`);
    } finally {
      setLoadingMore(false);
    }
  };
  useEffect(() => {
    loadConversations();
    api.documents().then(setDocs).catch(() => {});
  }, [loadConversations]);
  useEffect(() => {
    bottomRef.current?.scrollIntoView({ behavior: "smooth", block: "end" });
  }, [messages]);

  const openConversation = async (id: number) => {
    if (busy) return;
    setDrawerOpen(false);
    setSource(null);
    setError("");
    try {
      const c = await api.conversation(id);
      setActiveId(id);
      setMessages(c.messages);
    } catch (e) {
      setError(`Could not open conversation: ${(e as Error).message}`);
    }
  };

  const newChat = () => {
    if (busy) return;
    setDrawerOpen(false);
    setActiveId(null);
    setMessages([]);
    setSource(null);
  };

  const removeConversation = async (id: number) => {
    try {
      await api.deleteConversation(id);
      toast("ok", "Conversation deleted");
      setConversations((prev) => prev.filter((c) => c.id !== id));
      if (id === activeId) newChat();
    } catch (e) {
      setError(`Could not delete conversation: ${(e as Error).message}`);
    }
  };

  const updateLast = (fn: (m: ChatMessage) => ChatMessage) =>
    setMessages((prev) => [...prev.slice(0, -1), fn(prev[prev.length - 1])]);

  const send = async (text?: string) => {
    const question = (text ?? input).trim();
    if (!question || busy) return;
    setInput("");
    setBusy(true);
    setMessages((prev) => [
      ...prev,
      { role: "user", content: question, citations: [] },
      { role: "assistant", content: "", citations: [], streaming: true },
    ]);
    const controller = new AbortController();
    abortRef.current = controller;
    setTakingLong(false);
    setStage("searching");
    // Chat streams are exempt from the request timeout (local models can
    // be slow), but say so instead of leaving silent typing dots.
    const longTimer = setTimeout(() => setTakingLong(true), 20_000);
    let convId = activeId;
    await streamChat(
      question,
      activeId,
      {
        onStage: (st) => setStage(st),
        onMeta: (m) => {
          convId = m.conversation_id;
          setActiveId(m.conversation_id);
          updateLast((last) => ({ ...last, citations: m.citations, trace_id: m.trace_id }));
        },
        onToken: (t) => {
          clearTimeout(longTimer);
          setTakingLong(false);
          updateLast((last) => ({ ...last, content: last.content + t }));
        },
        onDone: () => updateLast((last) => ({ ...last, streaming: false })),
        onError: (e) => updateLast((last) => ({ ...last, streaming: false, error: e })),
      },
      controller.signal,
    );
    clearTimeout(longTimer);
    setTakingLong(false);
    setStage(null);
    updateLast((last) => ({ ...last, streaming: false }));
    setBusy(false);
    if (convId) {
      // Update the sidebar locally from what we already know (the stream
      // meta gave us the id) instead of refetching the history list
      // after every message.
      const cid: number = convId;
      const now = new Date().toISOString();
      const title = question.replace(/\n/g, " ").trim();
      setConversations((prev) => {
        const existing = prev.find((c) => c.id === cid);
        const entry: Conversation = existing
          ? { ...existing, updated_at: now }
          : {
              id: cid,
              title: title.length > 60 ? `${title.slice(0, 60)}…` : title,
              created_at: now,
              updated_at: now,
            };
        return [entry, ...prev.filter((c) => c.id !== cid)];
      });
    }
  };

  const stop = () => abortRef.current?.abort();

  const onKey = (e: KeyboardEvent<HTMLTextAreaElement>) => {
    if (e.key === "Enter" && !e.shiftKey) {
      e.preventDefault();
      send();
    }
  };

  // Sidebar grouping: Today / Yesterday / Previous 7 days / Older.
  const visibleConvs = conversations.filter((c) =>
    c.title.toLowerCase().includes(convSearch.trim().toLowerCase()),
  );
  const convGroups: { label: string; items: Conversation[] }[] = (() => {
    const startOfDay = (d: Date) => new Date(d.getFullYear(), d.getMonth(), d.getDate()).getTime();
    const today = startOfDay(new Date());
    const day = 86_400_000;
    const buckets: Record<string, Conversation[]> = {
      Today: [], Yesterday: [], "Previous 7 days": [], Older: [],
    };
    for (const c of visibleConvs) {
      const t = new Date(c.updated_at).getTime();
      if (t >= today) buckets.Today.push(c);
      else if (t >= today - day) buckets.Yesterday.push(c);
      else if (t >= today - 7 * day) buckets["Previous 7 days"].push(c);
      else buckets.Older.push(c);
    }
    return Object.entries(buckets)
      .filter(([, items]) => items.length > 0)
      .map(([label, items]) => ({ label, items }));
  })();

  const sidebar = (
    <div className="flex min-h-0 flex-1 flex-col">
      <div className="space-y-3 p-4 pb-3">
        <button
          onClick={newChat}
          className="flex w-full items-center justify-center gap-2 rounded-lg border border-lavender-3 bg-white py-2.5 text-sm font-medium text-slate-800 shadow-sm transition hover:border-brand/50 hover:text-brand dark:border-white/15 dark:bg-white/10 dark:text-white"
        >
          <PlusIcon width={16} height={16} /> New chat
        </button>
        <label className="flex items-center gap-2 rounded-lg border border-lavender-3/80 bg-white/70 px-3 py-2 transition focus-within:border-brand/60 dark:border-white/15 dark:bg-white/10">
          <SearchIcon width={15} height={15} className="shrink-0 text-slate-400" />
          <input
            value={convSearch}
            onChange={(e) => setConvSearch(e.target.value)}
            placeholder="Search history…"
            aria-label="Search conversation history"
            className="w-full bg-transparent text-sm outline-none placeholder:text-slate-400 dark:text-white"
          />
        </label>
      </div>
      <div className="nice-scroll flex-1 space-y-4 overflow-y-auto px-3 pb-3">
        {convLoading ? (
          <div>
            <SkeletonRows rows={4} />
            {convSlow && <WakingNotice className="mx-1 text-xs" />}
          </div>
        ) : conversations.length === 0 ? (
          <p className="px-2 py-4 text-xs leading-relaxed text-slate-500 dark:text-slate-400">
            No conversations yet. Ask your first question below — your history stays private to
            your account.
          </p>
        ) : visibleConvs.length === 0 ? (
          <p className="px-2 py-4 text-xs leading-relaxed text-slate-500 dark:text-slate-400">
            No conversations match “{convSearch}”.
          </p>
        ) : null}
        {convGroups.map((group) => (
          <div key={group.label}>
            <div className="px-2 pb-1.5 text-[11px] font-semibold uppercase tracking-wider text-slate-500">
              {group.label}
            </div>
            <div className="space-y-0.5">
              {group.items.map((c) => (
                <div
                  key={c.id}
                  className={`group flex cursor-pointer items-center gap-2 rounded-xl px-2.5 py-2 text-sm transition ${
                    c.id === activeId
                      ? "bg-lavender-2 font-medium text-brand dark:bg-brand/40 dark:text-white"
                      : "text-slate-600 hover:bg-white/70 hover:text-brand dark:text-slate-300 dark:hover:bg-white/10 dark:hover:text-white"
                  }`}
                  onClick={() => openConversation(c.id)}
                >
                  <ChatIcon width={15} height={15} className="shrink-0 opacity-70" />
                  <span className="flex-1 truncate">{c.title}</span>
                  <button
                    onClick={(e) => {
                      e.stopPropagation();
                      removeConversation(c.id);
                    }}
                    className="shrink-0 rounded-md p-0.5 opacity-0 transition hover:text-red-300 focus:opacity-100 group-hover:opacity-100 max-md:opacity-60"
                    title="Delete conversation"
                    aria-label={`Delete conversation: ${c.title}`}
                  >
                    <TrashIcon width={14} height={14} />
                  </button>
                </div>
              ))}
            </div>
          </div>
        ))}
        {hasMoreConvs && !convSearch && (
          <button
            onClick={loadMoreConversations}
            disabled={loadingMore}
            className="w-full rounded-lg border border-lavender-3 bg-white/70 py-2 text-xs font-medium text-slate-600 transition hover:text-brand disabled:opacity-50 dark:border-white/15 dark:bg-white/10 dark:text-slate-200"
          >
            {loadingMore ? "Loading older chats…" : "Load older chats"}
          </button>
        )}
      </div>
      <p className="flex items-start gap-1.5 border-t border-lavender-3/70 px-4 py-3 text-[11px] leading-relaxed text-slate-500 dark:border-white/10 dark:text-slate-400">
        <ShieldIcon width={13} height={13} className="mt-0.5 shrink-0 text-brand dark:text-[#c9bcff]" />
        Your history is private to your account — not even admins can read it.
      </p>
    </div>
  );

  return (
    <div className="flex h-full min-h-0">
      {/* Conversations (desktop sidebar) */}
      <aside className="hidden w-72 shrink-0 flex-col border-r border-lavender-3/70 bg-lavender md:flex dark:border-white/10 dark:bg-[#1d1147] dark:text-white">
        {sidebar}
      </aside>

      {/* Conversations (mobile drawer — history was unreachable on phones) */}
      {drawerOpen && (
        <div className="fixed inset-0 z-40 md:hidden" role="dialog" aria-modal="true" aria-label="Conversation history">
          <button
            className="absolute inset-0 bg-slate-950/60 backdrop-blur-sm"
            onClick={() => setDrawerOpen(false)}
            aria-label="Close history"
          />
          <aside className="drawer-in absolute inset-y-0 left-0 flex w-80 max-w-[85vw] flex-col bg-lavender shadow-2xl dark:bg-[#1d1147] dark:text-white">
            <div className="flex items-center justify-between px-4 pt-4">
              <span className="flex items-center gap-2 text-sm font-semibold">
                <HistoryIcon width={16} height={16} className="text-brand dark:text-[#c9bcff]" /> History
              </span>
              <button
                onClick={() => setDrawerOpen(false)}
                className="rounded-full p-1.5 text-slate-500 hover:bg-white hover:text-brand dark:text-slate-300 dark:hover:bg-white/10 dark:hover:text-white"
                aria-label="Close history"
              >
                <CloseIcon width={16} height={16} />
              </button>
            </div>
            {sidebar}
          </aside>
        </div>
      )}

      {/* Messages */}
      <section className="flex min-w-0 flex-1 flex-col bg-white dark:bg-[#170d3d]">
        <div className="flex items-center gap-2 border-b border-slate-200/80 bg-white/70 px-3 py-2 backdrop-blur md:hidden dark:border-white/10 dark:bg-[#1d1147]/90">
          <button
            onClick={() => setDrawerOpen(true)}
            className="flex items-center gap-2 rounded-full border border-lavender-3 bg-lavender px-3.5 py-1.5 text-sm font-medium text-brand shadow-sm dark:border-white/15 dark:bg-white/10 dark:text-white"
          >
            <HistoryIcon width={15} height={15} /> History
          </button>
          <button
            onClick={newChat}
            className="flex items-center gap-1.5 rounded-full bg-brand px-3.5 py-1.5 text-sm font-medium text-white shadow"
          >
            <PlusIcon width={14} height={14} /> New chat
          </button>
          {conversations.length > 0 && (
            <span className="ml-auto text-xs text-slate-400">
              {conversations.length}{hasMoreConvs ? "+" : ""} chats
            </span>
          )}
        </div>
        {error && (
          <div className="mx-4 mt-3 flex items-center justify-between rounded-lg bg-red-50 px-4 py-2.5 text-sm text-red-700 dark:bg-red-950/50 dark:text-red-300">
            <span>{error}</span>
            <button onClick={() => setError("")} className="ml-3 shrink-0 font-medium hover:underline">
              Dismiss
            </button>
          </div>
        )}
        <div className="flex-1 overflow-y-auto">
          {messages.length === 0 ? (
            <div className="fade-up mx-auto flex h-full max-w-2xl flex-col items-center justify-center px-6 py-8 text-center">
              <div className="relative">
                <div className="relative grid h-16 w-16 place-items-center rounded-2xl bg-brand text-white">
                  <DocIcon width={28} height={28} />
                </div>
              </div>
              <h2 className="mt-6 text-[26px] font-bold leading-tight tracking-tight sm:text-3xl">
                {user?.full_name ? `Hi ${user.full_name.split(" ")[0]}, ask anything about your documents` : "Ask anything about your documents"}
              </h2>
              <p className="mt-2 max-w-md text-[15px] text-slate-500 dark:text-slate-400">Answers are grounded in the indexed documents and cite their sources — tap a citation to check it.</p>
              {!docs.some((d) => d.status === "indexed") && (
                <p className="mt-2 max-w-md text-sm text-slate-500 dark:text-slate-400">
                  No indexed documents yet — upload a PDF, TXT, Markdown or DOCX file in Documents
                  (scanned PDFs work too), wait for it to finish indexing, then ask about it here.
                </p>
              )}
              {docs.some((d) => d.status === "indexed") && (
                <p className="mt-4 inline-flex items-center gap-2 rounded-full bg-lavender-2/80 px-3.5 py-1.5 text-xs font-semibold text-brand ring-1 ring-lavender-3 dark:bg-brand/25 dark:text-[#c9bcff] dark:ring-brand/25">
                  <span className="h-1.5 w-1.5 animate-pulse rounded-full bg-emerald-500" />
                  Searching {docs.filter((d) => d.status === "indexed").length} documents ·{" "}
                  {docs.filter((d) => d.status === "indexed").reduce((sum, d) => sum + d.chunk_count, 0)} chunks
                </p>
              )}
              <div className="mt-7 grid w-full gap-2.5 sm:grid-cols-2">
                {(docs.filter((d) => d.status === "indexed").length
                  ? docs.filter((d) => d.status === "indexed").slice(0, 4).map(
                      (d) => `Summarise the key points of ${d.filename.replace(/\.[^.]+$/, "")}`)
                  : SUGGESTIONS
                ).map((s) => (
                  <button
                    key={s}
                    onClick={() => send(s)}
                    className="group rounded-2xl border border-slate-200 bg-white/90 p-4 text-left text-sm font-medium text-slate-700 shadow-sm transition hover:-translate-y-0.5 hover:border-[#c9bcff] hover:shadow-lg hover:shadow-brand/20 dark:border-white/10 dark:bg-[#1d1147] dark:text-slate-200 dark:hover:border-[#7a63ff]"
                  >
                    <ChatIcon width={15} height={15} className="mb-2 text-brand" />
                    <span className="block">{s}</span>
                  </button>
                ))}
              </div>
            </div>
          ) : (
            <div className="mx-auto max-w-3xl space-y-5 px-3 py-6 sm:px-4">
              {messages.map((m, i) =>
                m.role === "user" ? (
                  <div key={i} className="flex justify-end">
                    <div className="fade-up max-w-[88%] whitespace-pre-wrap rounded-2xl rounded-br-md bg-brand px-4 py-3 text-[15px] leading-relaxed text-white sm:max-w-[80%]">{m.content}</div>
                  </div>
                ) : (
                  <div key={i} className="fade-up flex gap-2.5 sm:gap-3">
                    <div className="mt-1 grid h-8 w-8 shrink-0 place-items-center rounded-lg bg-slate-900 text-[11px] font-bold text-white dark:bg-white dark:text-slate-900">
                      AI
                    </div>
                    <div className="min-w-0 flex-1 rounded-3xl rounded-tl-md border border-slate-200/90 bg-white px-4 py-3 shadow-sm dark:border-white/10 dark:bg-[#1d1147]">
                      {m.content && ABSTENTION.test(m.content) && m.citations.length === 0 ? (
                        <div className="rounded-xl border border-amber-200 bg-amber-50 px-4 py-3 text-[15px] text-amber-900 dark:border-amber-500/30 dark:bg-amber-500/10 dark:text-amber-200">
                          <div className="font-semibold">Not found in your documents</div>
                          <p className="mt-0.5 text-sm">{m.content}</p>
                          <p className="mt-1 text-xs opacity-75">Try rephrasing, or upload a document covering this in your workspace.</p>
                        </div>
                      ) : m.content ? (
                        <Answer msg={m} onCite={setSource} />
                      ) : m.streaming ? (
                        <div className="flex items-center gap-2 py-2 text-sm text-slate-500 dark:text-slate-400" aria-live="polite">
                          <span className="flex gap-1">
                            <span className="typing-dot h-2 w-2 rounded-full bg-slate-400" />
                            <span className="typing-dot h-2 w-2 rounded-full bg-slate-400" />
                            <span className="typing-dot h-2 w-2 rounded-full bg-slate-400" />
                          </span>
                          {stage === "reranking" ? "Reranking sources…" : stage === "writing" ? "Writing answer…" : "Searching documents…"}
                        </div>
                      ) : null}
                      {m.streaming && stage && m.content && (
                        <div className="mt-1 text-xs text-slate-400">{stage === "writing" ? "Writing…" : "Searching…"}</div>
                      )}
                      {m.streaming && takingLong && (
                        <div className="mt-1 text-xs text-slate-500 dark:text-slate-400">
                          Still working — the server may be waking up, indexing, or the model is
                          thinking. You can keep waiting, or stop and retry.
                        </div>
                      )}
                      {m.error && <div className="mt-2 rounded-lg bg-red-50 px-3 py-2 text-sm text-red-700 dark:bg-red-950/50 dark:text-red-300">{m.error}</div>}
                      {m.citations.length > 0 && !m.streaming && (
                        <div className="mt-3 flex flex-wrap gap-2">
                          {m.citations.map((c) => (
                            <button
                              key={c.chunk_id}
                              onClick={() => setSource(c)}
                              className="flex max-w-xs items-center gap-1.5 rounded-lg border border-lavender-3 bg-lavender px-2.5 py-1 text-xs text-slate-600 hover:border-brand/60 hover:text-brand dark:border-white/15 dark:bg-brand/25 dark:text-slate-200"
                            >
                              <span className="font-semibold text-brand dark:text-[#b7a6ff]">{c.index}</span>
                              <span className="truncate">{c.document_name}</span>
                              <span className="shrink-0 text-slate-400">p.{c.page_number}</span>
                            </button>
                          ))}
                        </div>
                      )}
                      {!m.error && m.content && <FeedbackButtons msg={m} onShowSources={() => m.citations[0] && setSource(m.citations[0])} />}
                    </div>
                  </div>
                ),
              )}
              <div ref={bottomRef} />
            </div>
          )}
        </div>

        <div className="p-3 pb-4 sm:p-4">
          <div className="mx-auto flex max-w-3xl items-end gap-2 rounded-[1.75rem] border border-slate-200 bg-white p-2 shadow-xl shadow-slate-900/5 ring-1 ring-slate-900/5 transition focus-within:border-brand focus-within:shadow-brand/20 focus-within:ring-4 focus-within:ring-brand/15 dark:border-white/15 dark:bg-[#1d1147] dark:ring-white/5">
            <textarea
              value={input}
              onChange={(e) => setInput(e.target.value)}
              onKeyDown={onKey}
              rows={1}
              maxLength={4000}
              placeholder="Ask a question about your documents…"
              className="max-h-40 min-h-[44px] flex-1 resize-none bg-transparent px-3 py-2.5 text-[15px] outline-none placeholder:text-slate-400"
            />
            {busy ? (
              <button onClick={stop} className="rounded-full bg-slate-200 p-3 text-slate-700 transition hover:bg-slate-300 dark:bg-slate-700 dark:text-slate-100" title="Stop">
                <StopIcon />
              </button>
            ) : (
              <button
                onClick={() => send()}
                disabled={!input.trim()}
                className="rounded-xl bg-brand p-3 text-white transition hover:bg-brand-dark disabled:opacity-40"
                title="Send"
              >
                <SendIcon />
              </button>
            )}
          </div>
          <p className="mx-auto mt-2 max-w-3xl text-center text-[11px] text-slate-400">AI answers can be wrong. Check the cited sources for important decisions.</p>
        </div>
      </section>

      {/* Source panel */}
      {source && (
        <aside className="panel-in fixed inset-y-0 right-0 z-30 flex w-full max-w-md flex-col border-l border-lavender-3/70 bg-lavender shadow-2xl lg:static lg:shadow-none dark:border-white/10 dark:bg-[#1d1147]">
          <div className="flex items-start justify-between px-5 pb-2 pt-5">
            <div className="min-w-0">
              <div className="text-xs font-bold uppercase tracking-wide text-brand dark:text-[#c9bcff]">Source [{source.index}]</div>
              <div className="truncate text-lg font-semibold">{source.document_name}</div>
            </div>
            <button onClick={() => setSource(null)} className="rounded-lg p-1.5 hover:bg-white dark:hover:bg-white/10" aria-label="Close source">
              <CloseIcon />
            </button>
          </div>
          <div className="nice-scroll space-y-3 overflow-y-auto px-5 pb-5 text-sm">
            <div className="flex flex-wrap gap-2 text-xs">
              <span className="rounded-md border border-lavender-3 bg-white px-2 py-1 dark:border-white/15 dark:bg-white/10">Page {source.page_number}</span>
              {source.section_title && <span className="rounded-md border border-lavender-3 bg-white px-2 py-1 dark:border-white/15 dark:bg-white/10">{source.section_title}</span>}
              <span className="rounded-md border border-lavender-3 bg-white px-2 py-1 dark:border-white/15 dark:bg-white/10">Relevance {source.score.toFixed(3)}</span>
            </div>
            <p className="whitespace-pre-wrap rounded-xl border border-lavender-3/80 bg-white p-4 leading-relaxed text-slate-700 dark:border-white/10 dark:bg-[#170d3d] dark:text-slate-200">{source.snippet}{source.snippet.length >= 400 ? "…" : ""}</p>
          </div>
        </aside>
      )}
      <Toasts toasts={toasts} />
    </div>
  );
}
