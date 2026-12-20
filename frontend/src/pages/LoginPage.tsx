import { useEffect, useState, type FormEvent } from "react";
import { api } from "../api";
import { useAuth } from "../auth";
import { useSlowFlag, WakingNotice } from "../components/SlowNotice";
import { CheckIcon, Logo, ShieldIcon } from "../components/Icons";
import { ThemeToggle } from "../components/ThemeToggle";

export default function LoginPage({ initialMode = "login" }: { initialMode?: "login" | "register" }) {
  const { login, register } = useAuth();
  const [mode, setMode] = useState<"login" | "register">(initialMode);
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [name, setName] = useState("");
  const [error, setError] = useState(() => {
    // Backend redirects Google failures back here with a friendly message.
    const m = window.location.hash.match(/google_error=([^&]+)/);
    return m ? decodeURIComponent(m[1].replace(/\+/g, " ")) : "";
  });
  const [busy, setBusy] = useState(false);
  const [googleEnabled, setGoogleEnabled] = useState(false);
  const [checking, setChecking] = useState(true);
  const slow = useSlowFlag(checking || busy);
  useEffect(() => {
    api
      .googleStatus()
      .then((r) => setGoogleEnabled(r.enabled))
      .catch(() => setGoogleEnabled(false))
      .finally(() => setChecking(false));
  }, []);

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
    "w-full rounded-lg border border-lavender-3 bg-white px-3.5 py-2.5 text-sm outline-none transition placeholder:text-slate-400 focus:border-brand focus:ring-4 focus:ring-brand/15 dark:border-white/15 dark:bg-[#1d1147]";

  const features = [
    "Hybrid search: semantic vectors + BM25 keywords, fused and reranked",
    "Every answer cites the document and page it came from",
    "Runs fully local with Ollama, or on any OpenAI-compatible API",
    "Private workspaces: your uploads and questions are visible only to you — not even admins",
    "Role-based access, audit traces and answer-quality scores",
  ];

  return (
    <div className="flex min-h-full">
      {/* Stitch: flat indigo brand panel (desktop) */}
      <div className="hidden w-1/2 flex-col justify-between bg-brand p-12 text-white lg:flex">
        <div className="[&_div]:text-white [&_.text-slate-500]:text-[#c9bcff] [&_.bg-brand]:bg-white/15">
          <Logo />
        </div>
        <div className="max-w-lg">
          <h1 className="text-4xl font-semibold leading-[1.15] tracking-tight">
            Answers from your company's documents, with sources you can check.
          </h1>
          <ul className="mt-9 space-y-4 text-sm text-[#e6dfff]">
            {features.map((f) => (
              <li key={f} className="flex items-start gap-3">
                <span className="mt-0.5 shrink-0 text-[#c9bcff]">
                  <CheckIcon width={15} height={15} />
                </span>
                {f}
              </li>
            ))}
          </ul>
        </div>
        <p className="text-xs text-[#c9bcff]">Private by design. Your documents stay on your infrastructure.</p>
      </div>

      {/* Form side */}
      <div className="relative flex flex-1 items-center justify-center bg-white p-4 sm:p-6 dark:bg-[#170d3d]">
        <div className="absolute right-4 top-4">
          <ThemeToggle />
        </div>
        <form
          onSubmit={submit}
          className="fade-up w-full max-w-sm space-y-5"
        >
          <a href="#/" className="inline-block text-sm font-medium text-slate-500 transition hover:text-brand dark:text-slate-400 dark:hover:text-white">← Back to home</a>
          <Logo className="lg:hidden" />
          <div>
            <h2 className="text-[26px] font-bold tracking-tight">{mode === "login" ? "Sign in" : "Create an account"}</h2>
            <p className="mt-1 text-sm text-slate-500 dark:text-slate-400">
              {mode === "login" ? "Welcome back. Sign in to continue." : "The first account created becomes the admin."}
            </p>
          </div>
          {mode === "register" && (
            <label className="block space-y-1.5">
              <span className="text-sm font-medium">Full name</span>
              <input className={input} value={name} onChange={(e) => setName(e.target.value)} autoComplete="name" placeholder="Your name" />
            </label>
          )}
          <label className="block space-y-1.5">
            <span className="text-sm font-medium">Email</span>
            <input className={input} type="email" required value={email} onChange={(e) => setEmail(e.target.value)} autoComplete="email" placeholder="you@company.com" />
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
              placeholder={mode === "register" ? "At least 8 characters" : "Enter your password"}
            />
          </label>
          {error && <div className="rounded-xl border border-red-200 bg-red-50 px-3.5 py-2.5 text-sm text-red-700 dark:border-red-500/25 dark:bg-red-950/50 dark:text-red-300">{error}</div>}
          {slow && <WakingNotice />}
          {googleEnabled && (
            <>
              <a
                href="/api/auth/google/login"
                className="flex w-full items-center justify-center gap-2.5 rounded-lg border border-lavender-3 bg-white py-2.5 text-sm font-medium text-slate-700 shadow-sm transition hover:-translate-y-px hover:bg-slate-50 hover:shadow dark:border-white/15 dark:bg-[#1d1147] dark:text-slate-200 dark:hover:bg-white/10"
              >
                <svg width="18" height="18" viewBox="0 0 48 48" aria-hidden="true">
                  <path fill="#FFC107" d="M43.6 20.1H42V20H24v8h11.3C33.7 32.7 29.2 36 24 36c-6.6 0-12-5.4-12-12s5.4-12 12-12c3.1 0 5.8 1.2 8 3l5.7-5.7C34.3 6.1 29.3 4 24 4 13 4 4 13 4 24s9 20 20 20 20-9 20-20c0-1.3-.1-2.6-.4-3.9z"/>
                  <path fill="#FF3D00" d="m6.3 14.7 6.6 4.8C14.7 15.1 19 12 24 12c3.1 0 5.8 1.2 8 3l5.7-5.7C34.3 6.1 29.3 4 24 4 16.3 4 9.7 8.3 6.3 14.7z"/>
                  <path fill="#4CAF50" d="M24 44c5.2 0 9.9-2 13.4-5.2l-6.2-5.2C29.2 35.1 26.7 36 24 36c-5.2 0-9.6-3.3-11.3-8l-6.5 5C9.5 39.6 16.2 44 24 44z"/>
                  <path fill="#1976D2" d="M43.6 20.1H42V20H24v8h11.3c-.8 2.3-2.3 4.3-4.1 5.6l6.2 5.2C36.9 39.2 44 34 44 24c0-1.3-.1-2.6-.4-3.9z"/>
                </svg>
                Continue with Google
              </a>
              <div className="flex items-center gap-3 text-xs text-slate-400" aria-hidden="true">
                <span className="h-px flex-1 bg-slate-200 dark:bg-white/10" />
                or with email
                <span className="h-px flex-1 bg-slate-200 dark:bg-white/10" />
              </div>
            </>
          )}
          <button
            disabled={busy}
            className="w-full rounded-lg bg-brand py-2.5 text-sm font-medium text-white transition hover:bg-brand-dark disabled:opacity-60"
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
              className="font-semibold text-brand hover:underline dark:text-[#b7a6ff]"
            >
              {mode === "login" ? "Create one" : "Sign in"}
            </button>
          </p>
          <p className="flex items-start justify-center gap-1.5 text-center text-xs leading-relaxed text-slate-400">
            <ShieldIcon width={13} height={13} className="mt-0.5 shrink-0" />
            Your uploads and questions are visible only to you — not even admins.
          </p>
        </form>
      </div>
    </div>
  );
}
