import { useCallback, useEffect, useRef, useState, type KeyboardEvent } from "react";
import ReactMarkdown from "react-markdown";
import { api, streamChat, type ChatMessage, type Citation, type Conversation, type DocumentItem } from "../api";
import { Toasts, useToasts } from "../components/Toast";
import { useAuth } from "../auth";
import { ChatIcon, CloseIcon, PlusIcon, SendIcon, StopIcon, TrashIcon } from "../components/Icons";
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
                    className="mx-0.5 inline-flex h-5 min-w-5 items-center justify-center rounded-md bg-indigo-100 px-1 align-text-top text-[11px] font-semibold text-indigo-700 hover:bg-indigo-200 dark:bg-indigo-500/20 dark:text-indigo-300 dark:hover:bg-indigo-500/40"
                  >
                    {m[1]}
                  </button>
                  {c && (
                    <span className="pointer-events-none absolute bottom-full left-1/2 z-20 mb-1 hidden w-64 -translate-x-1/2 rounded-xl border border-slate-200 bg-white p-3 text-left text-xs font-normal text-slate-600 shadow-xl group-hover:block dark:border-slate-700 dark:bg-slate-900 dark:text-slate-300">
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
              <a href={href} target="_blank" rel="noreferrer" className="text-indigo-600 underline dark:text-indigo-400">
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
      ? "border-indigo-500 bg-indigo-50 text-indigo-700 dark:bg-indigo-500/15 dark:text-indigo-300"
      : "border-slate-200 text-slate-500 hover:border-indigo-300 dark:border-slate-700"}`;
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
            className="flex-1 rounded-lg border border-slate-300 px-2.5 py-1.5 text-sm outline-none focus:border-indigo-500 dark:border-slate-700 dark:bg-slate-900"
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
  const convSlow = useSlowFlag(convLoading);
  const { toasts, toast } = useToasts();
  const { user } = useAuth();
  const abortRef = useRef<AbortController | null>(null);
  const bottomRef = useRef<HTMLDivElement>(null);

  const loadConversations = useCallback(
    () =>
      api
        .conversations()
        .then(setConversations)
        .catch((e) => setError(`Could not load conversations: ${(e as Error).message}`))
        .finally(() => setConvLoading(false)),
    [],
  );
  useEffect(() => {
    loadConversations();
    api.documents().then(setDocs).catch(() => {});
  }, [loadConversations]);
  useEffect(() => {
    bottomRef.current?.scrollIntoView({ behavior: "smooth", block: "end" });
  }, [messages]);

  const openConversation = async (id: number) => {
    if (busy) return;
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
    setActiveId(null);
    setMessages([]);
    setSource(null);
  };

  const removeConversation = async (id: number) => {
    try {
      await api.deleteConversation(id);
      toast("ok", "Conversation deleted");
      if (id === activeId) newChat();
      loadConversations();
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
    if (convId) loadConversations();
  };

  const stop = () => abortRef.current?.abort();

  const onKey = (e: KeyboardEvent<HTMLTextAreaElement>) => {
    if (e.key === "Enter" && !e.shiftKey) {
      e.preventDefault();
      send();
    }
  };

  return (
    <div className="flex h-full min-h-0">
      {/* Conversations */}
      <aside className="hidden w-64 shrink-0 flex-col border-r border-slate-200 bg-white md:flex dark:border-slate-800 dark:bg-slate-900/40">
        <div className="p-3">
          <button
            onClick={newChat}
            className="flex w-full items-center justify-center gap-2 rounded-lg border border-slate-200 bg-white py-2 text-sm font-medium hover:bg-slate-50 dark:border-slate-700 dark:bg-slate-900 dark:hover:bg-slate-800"
          >
            <PlusIcon /> New chat
          </button>
        </div>
        <div className="flex-1 space-y-0.5 overflow-y-auto px-2 pb-3">
          {convLoading ? (
            <div>
              <SkeletonRows rows={4} />
              {convSlow && <WakingNotice className="mx-1 text-xs" />}
            </div>
          ) : (
            conversations.length === 0 && (
              <p className="px-2 py-4 text-xs leading-relaxed text-slate-500">
                No conversations yet. Ask your first question below — your history stays private to
                your account.
              </p>
            )
          )}
          {conversations.map((c) => (
            <div
              key={c.id}
              className={`group flex cursor-pointer items-center gap-2 rounded-lg px-2.5 py-2 text-sm ${
                c.id === activeId ? "bg-indigo-50 text-indigo-700 dark:bg-indigo-500/15 dark:text-indigo-300" : "hover:bg-slate-100 dark:hover:bg-slate-800"
              }`}
              onClick={() => openConversation(c.id)}
            >
              <ChatIcon width={15} height={15} className="shrink-0 opacity-60" />
              <span className="flex-1 truncate">{c.title}</span>
              <button
                onClick={(e) => {
                  e.stopPropagation();
                  removeConversation(c.id);
                }}
                className="opacity-0 transition hover:text-red-600 group-hover:opacity-100"
                title="Delete conversation"
              >
                <TrashIcon width={14} height={14} />
              </button>
            </div>
          ))}
        </div>
      </aside>

      {/* Messages */}
      <section className="flex min-w-0 flex-1 flex-col">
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
            <div className="mx-auto flex h-full max-w-2xl flex-col items-center justify-center px-6 text-center">
              <div className="grid h-12 w-12 place-items-center rounded-2xl bg-indigo-600 text-white shadow-lg shadow-indigo-600/20">
                <ChatIcon width={22} height={22} />
              </div>
              <h2 className="mt-4 text-xl font-semibold">
                {user?.full_name ? `Hi ${user.full_name.split(" ")[0]}, ask anything about your documents` : "Ask anything about your documents"}
              </h2>
              <p className="mt-1 text-sm text-slate-500 dark:text-slate-400">Answers are grounded in the indexed documents and cite their sources.</p>
              {!docs.some((d) => d.status === "indexed") && (
                <p className="mt-2 max-w-md text-sm text-slate-500 dark:text-slate-400">
                  No indexed documents yet — upload a PDF, TXT, Markdown or DOCX file in Documents
                  (scanned PDFs work too), wait for it to finish indexing, then ask about it here.
                </p>
              )}
              {docs.some((d) => d.status === "indexed") && (
                <p className="mt-2 text-xs font-medium text-slate-400">
                  Searching {docs.filter((d) => d.status === "indexed").length} documents ·{" "}
                  {docs.filter((d) => d.status === "indexed").reduce((sum, d) => sum + d.chunk_count, 0)} chunks
                </p>
              )}
              <div className="mt-6 grid w-full gap-2 sm:grid-cols-2">
                {(docs.filter((d) => d.status === "indexed").length
                  ? docs.filter((d) => d.status === "indexed").slice(0, 4).map(
                      (d) => `Summarise the key points of ${d.filename.replace(/\.[^.]+$/, "")}`)
                  : SUGGESTIONS
                ).map((s) => (
                  <button
                    key={s}
                    onClick={() => send(s)}
                    className="rounded-xl border border-slate-200 bg-white p-3 text-left text-sm text-slate-600 transition hover:border-indigo-300 hover:shadow-sm dark:border-slate-800 dark:bg-slate-900 dark:text-slate-300 dark:hover:border-indigo-500/50"
                  >
                    {s}
                  </button>
                ))}
              </div>
            </div>
          ) : (
            <div className="mx-auto max-w-3xl space-y-6 px-4 py-6">
              {messages.map((m, i) =>
                m.role === "user" ? (
                  <div key={i} className="flex justify-end">
                    <div className="max-w-[85%] whitespace-pre-wrap rounded-2xl rounded-br-md bg-indigo-600 px-4 py-2.5 text-[15px] text-white shadow-sm">{m.content}</div>
                  </div>
                ) : (
                  <div key={i} className="flex gap-3">
                    <div className="mt-0.5 grid h-7 w-7 shrink-0 place-items-center rounded-lg bg-slate-900 text-[11px] font-bold text-white dark:bg-slate-700">AI</div>
                    <div className="min-w-0 flex-1">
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
                              className="flex max-w-xs items-center gap-1.5 rounded-lg border border-slate-200 bg-white px-2.5 py-1 text-xs text-slate-600 hover:border-indigo-300 hover:text-indigo-700 dark:border-slate-700 dark:bg-slate-900 dark:text-slate-300 dark:hover:border-indigo-500/60"
                            >
                              <span className="font-semibold text-indigo-600 dark:text-indigo-400">{c.index}</span>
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

        <div className="border-t border-slate-200 bg-white/80 p-4 backdrop-blur dark:border-slate-800 dark:bg-slate-950/80">
          <div className="mx-auto flex max-w-3xl items-end gap-2 rounded-2xl border border-slate-300 bg-white p-2 shadow-sm focus-within:border-indigo-500 focus-within:ring-2 focus-within:ring-indigo-500/20 dark:border-slate-700 dark:bg-slate-900">
            <textarea
              value={input}
              onChange={(e) => setInput(e.target.value)}
              onKeyDown={onKey}
              rows={1}
              maxLength={4000}
              placeholder="Ask a question about your documents…"
              className="max-h-40 min-h-[40px] flex-1 resize-none bg-transparent px-2 py-2 text-[15px] outline-none"
            />
            {busy ? (
              <button onClick={stop} className="rounded-xl bg-slate-200 p-2.5 text-slate-700 hover:bg-slate-300 dark:bg-slate-700 dark:text-slate-100" title="Stop">
                <StopIcon />
              </button>
            ) : (
              <button
                onClick={() => send()}
                disabled={!input.trim()}
                className="rounded-xl bg-indigo-600 p-2.5 text-white transition hover:bg-indigo-500 disabled:opacity-40"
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
        <aside className="fixed inset-y-0 right-0 z-30 flex w-full max-w-md flex-col border-l border-slate-200 bg-white shadow-xl lg:static lg:shadow-none dark:border-slate-800 dark:bg-slate-900">
          <div className="flex items-center justify-between border-b border-slate-200 px-4 py-3 dark:border-slate-800">
            <div className="min-w-0">
              <div className="text-xs font-medium uppercase tracking-wide text-slate-500">Source [{source.index}]</div>
              <div className="truncate font-medium">{source.document_name}</div>
            </div>
            <button onClick={() => setSource(null)} className="rounded-lg p-1.5 hover:bg-slate-100 dark:hover:bg-slate-800" aria-label="Close source">
              <CloseIcon />
            </button>
          </div>
          <div className="space-y-3 overflow-y-auto p-4 text-sm">
            <div className="flex flex-wrap gap-2 text-xs">
              <span className="rounded-md bg-slate-100 px-2 py-1 dark:bg-slate-800">Page {source.page_number}</span>
              {source.section_title && <span className="rounded-md bg-slate-100 px-2 py-1 dark:bg-slate-800">{source.section_title}</span>}
              <span className="rounded-md bg-slate-100 px-2 py-1 dark:bg-slate-800">Relevance {source.score.toFixed(3)}</span>
            </div>
            <p className="whitespace-pre-wrap leading-relaxed text-slate-700 dark:text-slate-300">{source.snippet}{source.snippet.length >= 400 ? "…" : ""}</p>
          </div>
        </aside>
      )}
      <Toasts toasts={toasts} />
    </div>
  );
}
