import { useState, type FormEvent } from "react";
import { useAuth } from "../auth";
import { Logo } from "../components/Icons";
import { ThemeToggle } from "../components/ThemeToggle";

export default function LoginPage() {
  const { login, register } = useAuth();
  const [mode, setMode] = useState<"login" | "register">("login");
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [name, setName] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    setError("");
    setBusy(true);
    try {
      if (mode === "login") await login(email, password);
      else await register(email, password, name);
    } catch (err) {
      setError((err as Error).message);
    } finally {
      setBusy(false);
    }
  };

  const input =
    "w-full rounded-lg border border-slate-300 bg-white px-3 py-2.5 text-sm outline-none transition focus:border-indigo-500 focus:ring-2 focus:ring-indigo-500/20 dark:border-slate-700 dark:bg-slate-900";

  return (
    <div className="flex min-h-full">
      <div className="hidden w-1/2 flex-col justify-between bg-gradient-to-br from-indigo-600 via-indigo-700 to-slate-900 p-12 text-white lg:flex">
        <Logo className="[&_div]:text-white" />
        <div className="max-w-md">
          <h1 className="text-3xl font-semibold leading-tight">Answers from your company's documents, with sources you can check.</h1>
          <ul className="mt-8 space-y-3 text-sm text-indigo-100">
            <li>Hybrid search: semantic vectors + BM25 keywords, fused and reranked</li>
            <li>Every answer cites the document and page it came from</li>
            <li>Runs fully local with Ollama, or on any OpenAI-compatible API</li>
            <li>Role-based access, audit traces and answer-quality scores</li>
          </ul>
        </div>
        <p className="text-xs text-indigo-200">Private by design. Your documents stay on your infrastructure.</p>
      </div>

      <div className="relative flex flex-1 items-center justify-center p-6">
        <div className="absolute right-4 top-4">
          <ThemeToggle />
        </div>
        <form onSubmit={submit} className="w-full max-w-sm space-y-5">
          <Logo className="lg:hidden" />
          <div>
            <h2 className="text-2xl font-semibold">{mode === "login" ? "Sign in" : "Create an account"}</h2>
            <p className="mt-1 text-sm text-slate-500 dark:text-slate-400">
              {mode === "login" ? "Welcome back. Sign in to continue." : "The first account created becomes the admin."}
            </p>
          </div>
          {mode === "register" && (
            <label className="block space-y-1.5">
              <span className="text-sm font-medium">Full name</span>
              <input className={input} value={name} onChange={(e) => setName(e.target.value)} autoComplete="name" />
            </label>
          )}
          <label className="block space-y-1.5">
            <span className="text-sm font-medium">Email</span>
            <input className={input} type="email" required value={email} onChange={(e) => setEmail(e.target.value)} autoComplete="email" />
          </label>
          <label className="block space-y-1.5">
            <span className="text-sm font-medium">Password</span>
            <input
              className={input}
              type="password"
              required
              minLength={mode === "register" ? 8 : undefined}
              value={password}
              onChange={(e) => setPassword(e.target.value)}
              autoComplete={mode === "login" ? "current-password" : "new-password"}
            />
          </label>
          {error && <div className="rounded-lg bg-red-50 px-3 py-2 text-sm text-red-700 dark:bg-red-950/50 dark:text-red-300">{error}</div>}
          <button
            disabled={busy}
            className="w-full rounded-lg bg-indigo-600 py-2.5 text-sm font-medium text-white shadow-sm transition hover:bg-indigo-500 disabled:opacity-60"
          >
            {busy ? "Please wait…" : mode === "login" ? "Sign in" : "Create account"}
          </button>
          <p className="text-center text-sm text-slate-500 dark:text-slate-400">
            {mode === "login" ? "No account yet?" : "Already have an account?"}{" "}
            <button
              type="button"
              onClick={() => {
                setMode(mode === "login" ? "register" : "login");
                setError("");
              }}
              className="font-medium text-indigo-600 hover:underline dark:text-indigo-400"
            >
              {mode === "login" ? "Create one" : "Sign in"}
            </button>
          </p>
        </form>
      </div>
    </div>
  );
}
