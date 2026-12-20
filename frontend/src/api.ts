// Typed API client for the FastAPI backend.

export type Role = "admin" | "user";

export interface User {
  id: number;
  email: string;
  full_name: string;
  role: Role;
  is_active: boolean;
  created_at: string;
}

export interface Citation {
  index: number;
  chunk_id: string;
  document_id: number;
  document_name: string;
  page_number: number;
  section_title: string | null;
  snippet: string;
  score: number;
}

export interface ChatMessage {
  id?: number;
  role: "user" | "assistant";
  content: string;
  trace_id?: string | null;
  citations: Citation[];
  feedback?: "up" | "down" | null;
  error?: string;
  streaming?: boolean;
}

export interface Conversation {
  id: number;
  title: string;
  created_at: string;
  updated_at: string;
}

export interface DocumentItem {
  id: number;
  filename: string;
  file_size: number;
  status: "uploaded" | "parsing" | "ocr" | "chunking" | "indexing" | "indexed" | "failed";
  error_message: string | null;
  chunk_count: number;
  upload_time: string;
  visibility: "all" | "admin_only" | "restricted";
  allowed_user_ids: number[];
  // null = shared library; otherwise the owning user (private workspace)
  owner_id: number | null;
}

export interface TraceSummary {
  id: string;
  query: string;
  rewritten_query: string | null;
  generated_answer: string;
  faithfulness_score: number | null;
  answer_relevancy_score: number | null;
  context_precision_score: number | null;
  context_recall_score: number | null;
  retry_count: number;
  latency_ms: number | null;
  model_name: string | null;
  user_email: string | null;
  timestamp: string;
}

export interface PipelineStage {
  latency_ms: number;
  hits: { chunk_id: string; score: number }[];
}

export interface TraceDetail extends TraceSummary {
  evaluation_reasoning: string | null;
  pipeline: Record<"vector" | "bm25" | "fusion" | "rerank" | "final", PipelineStage> | null;
  feedback: { up: number; down: number; reasons: string[] } | null;
  chunks: {
    chunk_id: string;
    document_name: string;
    page_number: number;
    text: string;
    rank_score: number;
    is_reranked: boolean;
  }[];
}

export interface Stats {
  users: number;
  documents: number;
  documents_indexed: number;
  documents_failed: number;
  conversations: number;
  queries: number;
  avg_faithfulness: number | null;
  avg_answer_relevancy: number | null;
  avg_latency_ms: number | null;
  // Private workspaces are aggregate-only for admins (no filenames/content).
  private_documents: number;
  shared_documents: number;
  private_storage_bytes: number;
  shared_storage_bytes: number;
  private_chunks: number;
  feedback_up: number;
  feedback_down: number;
  satisfaction_pct: number | null;
}

export interface KnowledgeGap {
  question: string;
  count: number;
  reasons: Record<string, number>;
  last_asked: string;
  example_trace_id: string;
}

export interface AuditEntry {
  id: number;
  user_email: string;
  action: string;
  target_type: string;
  target_id: string;
  details: string;
  created_at: string;
}

const TOKEN_KEY = "rag_token";

export const tokenStore = {
  get: () => localStorage.getItem(TOKEN_KEY),
  set: (t: string) => localStorage.setItem(TOKEN_KEY, t),
  clear: () => localStorage.removeItem(TOKEN_KEY),
};

export class ApiError extends Error {
  status: number;
  constructor(status: number, message: string) {
    super(message);
    this.status = status;
  }
}

let onUnauthorized: () => void = () => {};
export function setUnauthorizedHandler(fn: () => void) {
  onUnauthorized = fn;
}

const DEFAULT_TIMEOUT_MS = 30_000;
const UPLOAD_TIMEOUT_MS = 180_000;

async function request<T>(path: string, init: RequestInit = {}, timeoutMs = DEFAULT_TIMEOUT_MS): Promise<T> {
  const headers = new Headers(init.headers);
  const token = tokenStore.get();
  if (token) headers.set("Authorization", `Bearer ${token}`);
  if (init.body && !(init.body instanceof FormData)) headers.set("Content-Type", "application/json");
  // Without a timeout a hung backend leaves spinners running forever.
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), timeoutMs);
  const onOuterAbort = () => controller.abort();
  init.signal?.addEventListener("abort", onOuterAbort);
  let res: Response;
  try {
    res = await fetch(path, { ...init, headers, signal: controller.signal });
  } catch (e) {
    if ((e as Error).name === "AbortError" && !init.signal?.aborted) {
      throw new ApiError(0, `Request timed out after ${Math.round(timeoutMs / 1000)}s — is the server running?`);
    }
    throw e;
  } finally {
    clearTimeout(timer);
    init.signal?.removeEventListener("abort", onOuterAbort);
  }
  if (res.status === 401 && token) onUnauthorized();
  if (!res.ok) {
    let msg = `Request failed (${res.status})`;
    try {
      const body = await res.json();
      if (typeof body.detail === "string") msg = body.detail;
      if (body.errors?.length) msg = body.errors.map((e: { field: string; message: string }) => `${e.field}: ${e.message}`).join("; ");
    } catch {
      /* not JSON */
    }
    throw new ApiError(res.status, msg);
  }
  if (res.status === 204) return undefined as T;
  return res.json() as Promise<T>;
}

export const api = {
  login: (email: string, password: string) =>
    request<{ access_token: string; user: User }>("/api/auth/login/json", {
      method: "POST",
      body: JSON.stringify({ email, password }),
    }),
  register: (email: string, password: string, full_name: string) =>
    request<{ access_token: string; user: User }>("/api/auth/register", {
      method: "POST",
      body: JSON.stringify({ email, password, full_name }),
    }),
  me: () => request<User>("/api/auth/me"),
  googleStatus: () => request<{ enabled: boolean }>("/api/auth/google/status"),
  googleExchange: () =>
    request<{ access_token: string; user: User }>("/api/auth/google/exchange", { method: "POST" }),
  users: () => request<User[]>("/api/auth/users"),
  updateUser: (id: number, body: Partial<Pick<User, "role" | "is_active">>) =>
    request<User>(`/api/auth/users/${id}`, { method: "PATCH", body: JSON.stringify(body) }),

  documents: () => request<DocumentItem[]>("/api/documents"),
  upload: (files: File[]) => {
    const fd = new FormData();
    files.forEach((f) => fd.append("files", f));
    return request<DocumentItem[]>("/api/documents", { method: "POST", body: fd }, UPLOAD_TIMEOUT_MS);
  },
  deleteDocument: (id: number) => request<void>(`/api/documents/${id}`, { method: "DELETE" }),
  reindexDocument: (id: number) => request<DocumentItem>(`/api/documents/${id}/reindex`, { method: "POST" }),
  documentDetail: (id: number) => request<DocumentDetail>(`/api/documents/${id}/detail`),
  setVisibility: (id: number, visibility: DocumentItem["visibility"], allowed_user_ids: number[] = []) =>
    request<DocumentItem>(`/api/documents/${id}/visibility`, {
      method: "PATCH",
      body: JSON.stringify({ visibility, allowed_user_ids }),
    }),

  feedback: (trace_id: string, rating: "up" | "down", reason?: string) =>
    request<{ trace_id: string; rating: string }>("/api/chat/feedback", {
      method: "POST",
      body: JSON.stringify({ trace_id, rating, reason }),
    }),

  conversations: (limit = 50, offset = 0) =>
    request<Conversation[]>(`/api/chat/conversations?limit=${limit}&offset=${offset}`),
  conversation: (id: number) =>
    request<Conversation & { messages: ChatMessage[] }>(`/api/chat/conversations/${id}`),
  deleteConversation: (id: number) => request<void>(`/api/chat/conversations/${id}`, { method: "DELETE" }),

  traces: () => request<TraceSummary[]>("/api/admin/traces?limit=100"),
  trace: (id: string) => request<TraceDetail>(`/api/admin/traces/${id}`),
  stats: () => request<Stats>("/api/admin/stats"),
  unanswered: () => request<{ scanned: number; gaps: KnowledgeGap[] }>("/api/admin/unanswered"),
  audit: (action?: string) =>
    request<AuditEntry[]>(`/api/admin/audit?limit=100${action ? `&action=${encodeURIComponent(action)}` : ""}`),
};

export interface DocumentDetail extends DocumentItem {
  times_cited: number;
  chunks: { id: string; page_number: number; section_title: string | null; text: string }[];
}

export interface StreamHandlers {
  onStage?: (stage: "searching" | "reranking" | "writing") => void;
  onMeta: (m: { conversation_id: number; trace_id: string; citations: Citation[] }) => void;
  onToken: (t: string) => void;
  onDone: () => void;
  onError: (msg: string) => void;
}

/** POST + Server-Sent Events reader (EventSource can't send POST bodies or auth headers). */
export async function streamChat(message: string, conversationId: number | null, h: StreamHandlers, signal?: AbortSignal) {
  const token = tokenStore.get();
  let res: Response;
  try {
    res = await fetch("/api/chat/stream", {
      method: "POST",
      headers: { "Content-Type": "application/json", ...(token ? { Authorization: `Bearer ${token}` } : {}) },
      body: JSON.stringify({ message, conversation_id: conversationId }),
      signal,
    });
  } catch (e) {
    if ((e as Error).name !== "AbortError") h.onError("Network error - is the server running?");
    return;
  }
  if (res.status === 401) onUnauthorized();
  if (!res.ok || !res.body) {
    let msg = `Request failed (${res.status})`;
    try {
      msg = (await res.json()).detail ?? msg;
    } catch {
      /* ignore */
    }
    h.onError(msg);
    return;
  }
  const reader = res.body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";
  try {
    for (;;) {
      const { value, done } = await reader.read();
      if (done) break;
      buffer += decoder.decode(value, { stream: true });
      let idx;
      while ((idx = buffer.indexOf("\n\n")) !== -1) {
        const block = buffer.slice(0, idx);
        buffer = buffer.slice(idx + 2);
        let event = "message";
        let data = "";
        for (const line of block.split("\n")) {
          if (line.startsWith("event:")) event = line.slice(6).trim();
          else if (line.startsWith("data:")) data += line.slice(5).trim();
        }
        if (!data) continue;
        const payload = JSON.parse(data);
        if (event === "stage") h.onStage?.(payload.stage);
        else if (event === "meta") h.onMeta(payload);
        else if (event === "token") h.onToken(payload.text);
        else if (event === "done") h.onDone();
        else if (event === "error") h.onError(payload.detail ?? "Something went wrong");
      }
    }
  } catch (e) {
    if ((e as Error).name !== "AbortError") h.onError("Connection lost while streaming the answer");
  }
}
