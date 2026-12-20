import { useCallback, useEffect, useRef, useState, type DragEvent } from "react";
import { api, type DocumentDetail, type DocumentItem } from "../api";
import { SkeletonRows, Toasts, useToasts } from "../components/Toast";
import { useAuth } from "../auth";
import { DocIcon, RefreshIcon, TrashIcon, UploadIcon } from "../components/Icons";
import { useSlowFlag, WakingNotice } from "../components/SlowNotice";

const ACCEPT = ".pdf,.txt,.md,.docx";
const BUSY = new Set(["uploaded", "parsing", "ocr", "chunking", "indexing"]);

// "ocr" = scanned PDF being read page by page; it is slow, so label it
// plainly instead of showing the raw status.
const STATUS_LABEL: Record<string, string> = { ocr: "OCR (scanned PDF)" };

function formatSize(bytes: number) {
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / 1024 / 1024).toFixed(1)} MB`;
}

const STAGES = ["uploaded", "parsing", "chunking", "indexing", "indexed"];

function ProcessingBar({ doc }: { doc: DocumentItem }) {
  if (doc.status === "indexed" || doc.status === "failed") return null;
  // OCR happens inside the parsing stage, just slower.
  const idx = Math.max(0, STAGES.indexOf(doc.status === "ocr" ? "parsing" : doc.status));
  return (
    <div className="mt-1.5 pl-7" aria-label={`Processing: ${doc.status}`}>
      <div className="flex max-w-xs gap-1">
        {STAGES.slice(0, 4).map((st, i) => (
          <span key={st} title={st} className={`h-1.5 flex-1 rounded ${i <= idx ? "bg-brand" : "bg-slate-200 dark:bg-slate-700"}`} />
        ))}
      </div>
      <span className="text-[11px] capitalize text-slate-400">{STATUS_LABEL[doc.status] ?? doc.status}…</span>
    </div>
  );
}

function relativeDate(iso: string): string {
  const mins = Math.round((Date.now() - new Date(iso).getTime()) / 60000);
  if (mins < 1) return "just now";
  if (mins < 60) return `${mins}m ago`;
  const hours = Math.round(mins / 60);
  if (hours < 24) return `${hours}h ago`;
  const days = Math.round(hours / 24);
  return days < 30 ? `${days}d ago` : new Date(iso).toLocaleDateString();
}

function StatusBadge({ doc }: { doc: DocumentItem }) {
  const styles: Record<string, string> = {
    indexed: "bg-emerald-50 text-emerald-700 ring-emerald-600/20 dark:bg-emerald-500/10 dark:text-emerald-400",
    failed: "bg-red-50 text-red-700 ring-red-600/20 dark:bg-red-500/10 dark:text-red-400",
  };
  const cls = styles[doc.status] ?? "bg-amber-50 text-amber-700 ring-amber-600/20 dark:bg-amber-500/10 dark:text-amber-400";
  return (
    <span title={doc.error_message ?? undefined} className={`inline-flex items-center gap-1.5 rounded-full px-2 py-0.5 text-xs font-medium ring-1 ring-inset ${cls}`}>
      {BUSY.has(doc.status) && <span className="h-1.5 w-1.5 animate-pulse rounded-full bg-current" />}
      {STATUS_LABEL[doc.status] ?? doc.status}
    </span>
  );
}

export default function DocumentsPage() {
  const { user } = useAuth();
  const isAdmin = user?.role === "admin";
  const [docs, setDocs] = useState<DocumentItem[]>([]);
  const [drag, setDrag] = useState(false);
  const [uploading, setUploading] = useState(false);
  const [message, setMessage] = useState<{ kind: "ok" | "err"; text: string } | null>(null);
  const [query, setQuery] = useState("");
  const [pending, setPending] = useState<Set<number>>(new Set());
  const [loading, setLoading] = useState(true);
  const slow = useSlowFlag(loading);
  const [detail, setDetail] = useState<DocumentDetail | null>(null);
  const { toasts, toast } = useToasts();
  const fileRef = useRef<HTMLInputElement>(null);

  const load = useCallback(() => api.documents().then(setDocs).catch((e) => setMessage({ kind: "err", text: e.message })).finally(() => setLoading(false)), []);
  useEffect(() => {
    load();
  }, [load]);
  // poll while anything is still being ingested
  useEffect(() => {
    if (!docs.some((d) => BUSY.has(d.status))) return;
    const t = setInterval(load, 2000);
    return () => clearInterval(t);
  }, [docs, load]);

  const upload = async (files: File[]) => {
    if (!files.length) return;
    setUploading(true);
    setMessage(null);
    const ok: string[] = [];
    const errors: string[] = [];
    for (const f of files) {
      try {
        await api.upload([f]);
        ok.push(f.name);
      } catch (e) {
        errors.push(`${f.name}: ${(e as Error).message}`);
      }
    }
    setUploading(false);
    if (errors.length) setMessage({ kind: "err", text: errors.join(" · ") });
    else toast("ok", `Uploaded ${ok.length} file(s). Indexing has started.`);
    load();
  };

  const onDrop = (e: DragEvent) => {
    e.preventDefault();
    setDrag(false);
    upload(Array.from(e.dataTransfer.files));
  };

  const withPending = async (id: number, fn: () => Promise<void>) => {
    setPending((prev) => new Set(prev).add(id));
    try {
      await fn();
    } finally {
      setPending((prev) => {
        const next = new Set(prev);
        next.delete(id);
        return next;
      });
    }
  };

  const remove = (d: DocumentItem) => {
    if (!confirm(`Delete "${d.filename}"? Its ${d.chunk_count} chunks and embeddings will be removed and it will no longer be used for answers. This cannot be undone.`)) return;
    void withPending(d.id, async () => {
      try {
        await api.deleteDocument(d.id);
        toast("ok", `Deleted "${d.filename}"`);
        load();
      } catch (e) {
        setMessage({ kind: "err", text: (e as Error).message });
      }
    });
  };

  const reindex = (d: DocumentItem) =>
    withPending(d.id, async () => {
      try {
        await api.reindexDocument(d.id);
        toast("ok", `Re-indexing "${d.filename}"`);
      } catch (e) {
        toast("err", (e as Error).message);
      }
      load();
    });

  // Private docs are owner-only (admins included); admins manage shared.
  const canManage = (d: DocumentItem) =>
    d.owner_id !== null ? user != null && d.owner_id === user.id : isAdmin;
  const scopeBadge = (d: DocumentItem) =>
    d.owner_id === null ? "Shared" : user != null && d.owner_id === user.id ? "Mine" : "Private";

  const openDetail = (d: DocumentItem) => {
    if (!canManage(d)) return;
    api.documentDetail(d.id).then(setDetail).catch((e) => toast("err", (e as Error).message));
  };

  const changeVisibility = (d: DocumentItem, visibility: DocumentItem["visibility"]) =>
    withPending(d.id, async () => {
      try {
        // "restricted" keeps the current allowed list; manage ids via API.
        await api.setVisibility(d.id, visibility, d.allowed_user_ids);
        setMessage({ kind: "ok", text: `"${d.filename}" visibility: ${visibility.replace("_", " ")}` });
      } catch (e) {
        setMessage({ kind: "err", text: (e as Error).message });
      }
      load();
    });

  const filtered = docs.filter((d) => d.filename.toLowerCase().includes(query.toLowerCase()));
  const indexed = docs.filter((d) => d.status === "indexed");

  return (
    <div className="h-full overflow-y-auto bg-lavender/60 dark:bg-transparent">
      <div className="mx-auto max-w-6xl space-y-6 p-4 sm:p-6">
        <div className="fade-up">
          <div className="flex flex-wrap items-end justify-between gap-4">
            <div>
              <h1 className="text-2xl font-bold tracking-tight sm:text-[28px]">Document library</h1>
              <p className="mt-1 text-sm text-slate-500 dark:text-slate-400">
                {indexed.length} indexed · {indexed.reduce((s, d) => s + d.chunk_count, 0)} chunks searchable
                {docs.some((d) => BUSY.has(d.status)) && " · indexing in progress…"}
              </p>
            </div>
            <input
              value={query}
              onChange={(e) => setQuery(e.target.value)}
              placeholder="Filter by name…"
              aria-label="Filter documents by name"
              className="w-full rounded-lg border border-lavender-3 bg-white px-4 py-2.5 text-sm outline-none transition placeholder:text-slate-400 focus:border-brand focus:ring-4 focus:ring-brand/15 sm:w-64 dark:border-white/15 dark:bg-[#1d1147]"
            />
          </div>
        </div>

        <div
          onDragOver={(e) => {
            e.preventDefault();
            setDrag(true);
          }}
          onDragLeave={() => setDrag(false)}
          onDrop={onDrop}
          onClick={() => fileRef.current?.click()}
          className={`cursor-pointer rounded-2xl border-2 border-dashed bg-lavender p-8 text-center transition dark:bg-brand/15 ${
            drag
              ? "scale-[1.01] border-brand bg-lavender-2 shadow-lg shadow-brand/10 dark:bg-brand/25"
              : "border-lavender-3 hover:border-brand/60 hover:shadow-md hover:shadow-brand/5 dark:border-white/20"
          }`}
        >
          <div className="mx-auto grid h-12 w-12 place-items-center rounded-xl bg-lavender-2 text-brand dark:bg-brand/40 dark:text-white">
            <UploadIcon width={22} height={22} />
          </div>
          <p className="mt-4 text-[15px] font-semibold">{uploading ? "Uploading…" : "Drop files here or click to browse"}</p>
          <p className="mt-1 text-xs text-slate-500">
            PDF, TXT, Markdown or DOCX ·{" "}
            {isAdmin
              ? "your uploads join the shared library"
              : "your uploads stay private to your workspace — only you can see them, not even admins"}
          </p>
          <input
            ref={fileRef}
            type="file"
            multiple
            accept={ACCEPT}
            className="hidden"
            onChange={(e) => {
              upload(Array.from(e.target.files ?? []));
              e.target.value = "";
            }}
          />
        </div>

        {message && (
          <div
            className={`rounded-lg px-4 py-2.5 text-sm ${
              message.kind === "ok" ? "bg-emerald-50 text-emerald-800 dark:bg-emerald-500/10 dark:text-emerald-300" : "bg-red-50 text-red-700 dark:bg-red-950/50 dark:text-red-300"
            }`}
          >
            {message.text}
          </div>
        )}

        <div className="overflow-x-auto rounded-2xl border border-lavender-3/80 bg-white shadow-sm shadow-brand/5 dark:border-white/10 dark:bg-[#1d1147]">
          {loading ? (
            <div>
              <SkeletonRows />
              {slow && <WakingNotice className="mx-4 mb-4" />}
            </div>
          ) : (
          <table className="w-full text-sm">
            <thead className="bg-lavender text-left text-xs uppercase tracking-wide text-slate-600 dark:bg-brand/25 dark:text-slate-300">
              <tr>
                <th className="px-4 py-3 font-medium">Name</th>
                <th className="hidden px-4 py-3 font-medium sm:table-cell">Size</th>
                <th className="hidden px-4 py-3 font-medium md:table-cell">Chunks</th>
                <th className="hidden px-4 py-3 font-medium md:table-cell">Uploaded</th>
                <th className="px-4 py-3 font-medium">Status</th>
                <th className="px-4 py-3 font-medium">Scope</th>
                {isAdmin && <th className="px-4 py-3 font-medium">Access</th>}
                <th className="px-4 py-3" />
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-100 dark:divide-white/10">
              {filtered.length === 0 && (
                <tr>
                  <td colSpan={8} className="px-4 py-10 text-center text-slate-500">
                    {docs.length === 0
                      ? "No documents yet. Drop a file above to get started — scanned PDFs are read with OCR automatically."
                      : "No documents match the filter."}
                  </td>
                </tr>
              )}
              {filtered.map((d) => (
                <tr key={d.id} className="transition hover:bg-lavender/60 dark:hover:bg-white/5">
                  <td className="px-4 py-3">
                    <div className="flex items-center gap-3">
                      <span className="grid h-9 w-9 shrink-0 place-items-center rounded-xl bg-lavender-2 text-brand dark:bg-brand/25 dark:text-[#b7a6ff]">
                        <DocIcon width={16} height={16} />
                      </span>
                      {canManage(d) ? (
                        <button onClick={() => openDetail(d)} className="truncate text-left font-medium hover:text-brand hover:underline" title="View document details">
                          {d.filename}
                        </button>
                      ) : (
                        <span className="truncate font-medium">{d.filename}</span>
                      )}
                    </div>
                    <ProcessingBar doc={d} />
                    {d.error_message && (
                      <div className="mt-1 pl-7 text-xs text-red-600 dark:text-red-400">
                        Failed: {d.error_message}
                        {canManage(d) && (
                          <button onClick={() => reindex(d)} className="ml-2 font-semibold underline" aria-label={`Retry indexing ${d.filename}`}>
                            Retry
                          </button>
                        )}
                      </div>
                    )}
                    {d.status === "uploaded" && Date.now() - new Date(d.upload_time).getTime() > 30_000 && (
                      <div className="mt-1 pl-7 text-xs text-amber-600 dark:text-amber-400">
                        Queued for over 30s — the ingestion worker may not be running (python -m backend.app.worker).
                      </div>
                    )}
                  </td>
                  <td className="hidden px-4 py-3 text-slate-500 sm:table-cell">{formatSize(d.file_size)}</td>
                  <td className="hidden px-4 py-3 text-slate-500 md:table-cell">{d.chunk_count}</td>
                  <td className="hidden px-4 py-3 text-slate-500 md:table-cell" title={new Date(d.upload_time).toLocaleString()}>{relativeDate(d.upload_time)}</td>
                  <td className="px-4 py-3">
                    <StatusBadge doc={d} />
                  </td>
                  <td className="px-4 py-3">
                    <span
                      className={`inline-flex rounded-full px-2.5 py-0.5 text-xs font-semibold ring-1 ring-inset ${
                        scopeBadge(d) === "Mine"
                          ? "bg-lavender text-brand ring-brand/20 dark:bg-brand/20 dark:text-[#c9bcff]"
                          : scopeBadge(d) === "Shared"
                            ? "bg-lavender text-slate-600 ring-lavender-3 dark:bg-brand/25 dark:text-slate-200 dark:ring-white/15"
                            : "bg-slate-100 text-slate-600 ring-slate-500/20 dark:bg-white/10 dark:text-slate-300"
                      }`}
                    >
                      {scopeBadge(d)}
                    </span>
                  </td>
                  {isAdmin && d.owner_id === null && (
                    <td className="px-4 py-3">
                      <select
                        value={d.visibility}
                        disabled={pending.has(d.id)}
                        onChange={(e) => changeVisibility(d, e.target.value as DocumentItem["visibility"])}
                        className="rounded-lg border border-slate-300 bg-white px-2 py-1 text-xs outline-none focus:border-brand disabled:opacity-40 dark:border-white/15 dark:bg-[#1d1147]"
                        title="Who can retrieve this document in chat"
                      >
                        <option value="all">Everyone</option>
                        <option value="admin_only">Admins only</option>
                        <option value="restricted">Restricted list</option>
                      </select>
                    </td>
                  )}
                  {isAdmin && d.owner_id !== null && <td className="px-4 py-3 text-xs text-slate-400">owner only</td>}
                  <td className="px-4 py-3 text-right whitespace-nowrap">
                    {canManage(d) && (<>
                      <button
                        onClick={() => reindex(d)}
                        disabled={BUSY.has(d.status) || pending.has(d.id)}
                        className="rounded-md p-1.5 text-slate-400 hover:bg-slate-100 hover:text-slate-700 disabled:cursor-not-allowed disabled:opacity-40 dark:hover:bg-white/10"
                        title={BUSY.has(d.status) ? "Indexing in progress" : "Re-index"} aria-label={`Re-index ${d.filename}`}
                      >
                        <RefreshIcon width={16} height={16} />
                      </button>
                      <button
                        onClick={() => remove(d)}
                        disabled={BUSY.has(d.status) || pending.has(d.id)}
                        className="rounded-md p-1.5 text-slate-400 hover:bg-red-50 hover:text-red-600 disabled:cursor-not-allowed disabled:opacity-40 dark:hover:bg-red-500/10"
                        title={BUSY.has(d.status) ? "Wait for indexing to finish" : "Delete"} aria-label={`Delete ${d.filename}`}
                      >
                        <TrashIcon width={16} height={16} />
                      </button>
                    </>)}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
          )}
        </div>
      </div>
      {detail && (
        <div className="fixed inset-0 z-40 flex justify-end bg-slate-900/40" onClick={() => setDetail(null)}>
          <div className="panel-in flex h-full w-full max-w-md flex-col bg-white shadow-2xl sm:rounded-l-3xl dark:bg-[#1d1147]" onClick={(e) => e.stopPropagation()}>
            <div className="border-b border-lavender-2 bg-lavender p-5 dark:border-white/10 dark:bg-brand/20">
              <div className="text-xs font-medium uppercase tracking-wide text-slate-500">Document</div>
              <div className="truncate font-semibold">{detail.filename}</div>
              <div className="mt-2 flex flex-wrap gap-2 text-xs text-slate-500">
                <span className="rounded-md bg-slate-100 px-2 py-1 dark:bg-white/10">{detail.status}</span>
                <span className="rounded-md bg-slate-100 px-2 py-1 dark:bg-white/10">{detail.chunk_count} chunks</span>
                <span className="rounded-md bg-slate-100 px-2 py-1 dark:bg-white/10">cited {detail.times_cited}×</span>
                <span className="rounded-md bg-slate-100 px-2 py-1 dark:bg-white/10">{formatSize(detail.file_size)}</span>
                <span className="rounded-md bg-slate-100 px-2 py-1 dark:bg-white/10" title={new Date(detail.upload_time).toLocaleString()}>
                  uploaded {relativeDate(detail.upload_time)}
                </span>
              </div>
              {detail.owner_id !== null && (
                <p className="mt-3 text-xs text-slate-500">
                  {user != null && detail.owner_id === user.id
                    ? "Private to your workspace — only you can search this document. Admins cannot read it."
                    : "Private workspace document — visible only to its owner."}
                </p>
              )}
              {isAdmin && detail.owner_id === null && (
              <label className="mt-3 block text-xs font-medium text-slate-500">
                Access
                <select
                  value={detail.visibility}
                  onChange={(e) => {
                    const v = e.target.value as DocumentItem["visibility"];
                    void api.setVisibility(detail.id, v, detail.allowed_user_ids)
                      .then((d) => { setDetail({ ...detail, visibility: d.visibility }); toast("ok", `Visibility: ${v.replace("_", " ")}`); load(); })
                      .catch((err) => toast("err", (err as Error).message));
                  }}
                  className="mt-1 block w-full rounded-lg border border-slate-300 bg-white px-2 py-1.5 text-sm outline-none focus:border-brand dark:border-white/15 dark:bg-[#1d1147]"
                >
                  <option value="all">Everyone</option>
                  <option value="admin_only">Admins only</option>
                  <option value="restricted">Restricted list</option>
                </select>
              </label>
              )}
              {detail.error_message && <p className="mt-2 text-xs text-red-600 dark:text-red-400">{detail.error_message}</p>}
            </div>
            <div className="nice-scroll flex-1 space-y-2 overflow-y-auto p-5">
              <h3 className="text-sm font-semibold">Chunk preview</h3>
              {detail.chunks.length === 0 && <p className="text-sm text-slate-500">No chunks yet.</p>}
              {detail.chunks.map((c) => (
                <div key={c.id} className="rounded-xl border border-slate-200 p-3 text-sm dark:border-white/10">
                  <div className="mb-1 text-xs text-slate-500">{c.id} · p.{c.page_number}{c.section_title ? ` · ${c.section_title}` : ""}</div>
                  <p className="line-clamp-4 text-slate-600 dark:text-slate-400">{c.text}</p>
                </div>
              ))}
            </div>
          </div>
        </div>
      )}
      <Toasts toasts={toasts} />
    </div>
  );
}
