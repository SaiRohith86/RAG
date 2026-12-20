import { useEffect, useState, type ComponentType, type SVGProps } from "react";
import { useAuth } from "./auth";
import { ChartIcon, ChatIcon, DocIcon, Logo, LogoutIcon } from "./components/Icons";
import { ThemeToggle } from "./components/ThemeToggle";
import AdminPage from "./pages/AdminPage";
import ChatPage from "./pages/ChatPage";
import DocumentsPage from "./pages/DocumentsPage";
import LandingPage from "./pages/LandingPage";
import LoginPage from "./pages/LoginPage";
import { useSlowFlag, WakingNotice } from "./components/SlowNotice";

type Page = "chat" | "documents" | "admin";

const NAV: { id: Page; label: string; icon: ComponentType<SVGProps<SVGSVGElement>>; admin?: boolean }[] = [
  { id: "chat", label: "Chat", icon: ChatIcon },
  { id: "documents", label: "Documents", icon: DocIcon },
  { id: "admin", label: "Admin", icon: ChartIcon, admin: true },
];

function usePage(): [Page, (p: Page) => void] {
  const read = (): Page => {
    const h = window.location.hash.replace("#/", "");
    return (["chat", "documents", "admin"] as Page[]).includes(h as Page) ? (h as Page) : "chat";
  };
  const [page, setPage] = useState<Page>(read);
  useEffect(() => {
    const onHash = () => setPage(read());
    window.addEventListener("hashchange", onHash);
    return () => window.removeEventListener("hashchange", onHash);
  }, []);
  return [page, (p) => (window.location.hash = `#/${p}`)];
}

export default function App() {
  const { user, loading, logout } = useAuth();
  const [page, go] = usePage();
  const [hash, setHash] = useState(() => window.location.hash);
  useEffect(() => {
    const onHash = () => setHash(window.location.hash);
    window.addEventListener("hashchange", onHash);
    return () => window.removeEventListener("hashchange", onHash);
  }, []);
  const slow = useSlowFlag(loading);

  if (loading) {
    return (
      <div className="grid h-full place-items-center p-6">
        <div className="w-full max-w-sm space-y-5 text-center">
          <div className="flex justify-center">
            <Logo />
          </div>
          <div className="space-y-2" aria-label="Loading">
            <div className="h-4 animate-pulse rounded-full bg-slate-200 dark:bg-white/10" />
            <div className="mx-auto h-4 w-2/3 animate-pulse rounded-full bg-slate-200 dark:bg-white/10" />
          </div>
          <p className="text-sm text-slate-500">Loading your workspace…</p>
          {slow && <WakingNotice />}
        </div>
      </div>
    );
  }
  if (!user) {
    // Public landing at the root; #/login and #/register open the form.
    // Deep links to app pages (#/chat etc.) and Google errors go to login.
    const route = hash.replace("#/", "").split(/[?&]/)[0];
    if (route === "register") return <LoginPage initialMode="register" />;
    if (route === "login" || route === "chat" || route === "documents" || route === "admin" || hash.includes("google_error")) {
      return <LoginPage />;
    }
    return (
      <LandingPage
        onSignIn={() => (window.location.hash = "#/login")}
        onRegister={() => (window.location.hash = "#/register")}
      />
    );
  }

  const isAdmin = user.role === "admin";
  const current = page === "admin" && !isAdmin ? "chat" : page;
  const initials = (user.full_name || user.email).slice(0, 2).toUpperCase();
  const navItems = NAV.filter((n) => !n.admin || isAdmin);

  return (
    <div className="flex h-full flex-col">
      {/* Stitch: white app bar, lavender active nav pill. */}
      <header className="relative z-20 flex h-16 shrink-0 items-center gap-3 border-b border-lavender-3/70 bg-white px-3 shadow-sm sm:px-5 dark:border-white/10 dark:bg-[#1a0f42] dark:text-white">
        <Logo />
        <nav className="relative ml-3 hidden items-center gap-1 sm:flex" aria-label="Main">
          {navItems.map((n) => (
            <button
              key={n.id}
              onClick={() => go(n.id)}
              aria-current={current === n.id ? "page" : undefined}
              className={`flex items-center gap-2 rounded-lg px-3.5 py-2 text-sm font-medium transition ${
                current === n.id
                  ? "bg-lavender-2 text-brand dark:bg-brand/40 dark:text-white"
                  : "text-slate-600 hover:bg-lavender hover:text-brand dark:text-slate-300 dark:hover:bg-white/10 dark:hover:text-white"
              }`}
            >
              <n.icon width={16} height={16} />
              {n.label}
            </button>
          ))}
        </nav>
        <div className="relative ml-auto flex items-center gap-1.5">
          <ThemeToggle />
          <div className="hidden items-center gap-2.5 border-l border-slate-200 dark:border-white/15 pl-3 md:flex">
            <div className="grid h-9 w-9 place-items-center rounded-full bg-lavender-2 text-xs font-bold text-brand dark:bg-brand/40 dark:text-white">
              {initials}
            </div>
            <div className="leading-tight">
              <div className="max-w-[12rem] truncate text-sm font-semibold">{user.full_name || user.email}</div>
              <div className="text-[11px] capitalize text-slate-500 dark:text-slate-400">{user.role}</div>
            </div>
          </div>
          <button
            onClick={() => { logout(); window.location.hash = "#/"; }}
            className="rounded-full p-2 text-slate-500 transition hover:bg-lavender hover:text-brand dark:text-slate-300 dark:hover:bg-white/10 dark:hover:text-white"
            title="Sign out"
            aria-label="Sign out"
          >
            <LogoutIcon />
          </button>
        </div>
      </header>

      <main className="min-h-0 flex-1 pb-16 sm:pb-0">
        {current === "chat" && <ChatPage />}
        {current === "documents" && <DocumentsPage />}
        {current === "admin" && <AdminPage />}
      </main>

      {/* Mobile bottom navigation (phones previously had icon-only top nav) */}
      <nav
        className="fixed inset-x-0 bottom-0 z-20 flex border-t border-lavender-3/70 bg-white/95 pb-[env(safe-area-inset-bottom)] backdrop-blur sm:hidden dark:border-white/10 dark:bg-[#1a0f42]/95 dark:text-white"
        aria-label="Main"
      >
        {navItems.map((n) => (
          <button
            key={n.id}
            onClick={() => go(n.id)}
            aria-current={current === n.id ? "page" : undefined}
            className={`flex flex-1 flex-col items-center gap-0.5 py-2.5 text-[11px] font-medium transition ${
              current === n.id ? "text-brand dark:text-[#c9bcff]" : "text-slate-500 dark:text-slate-400"
            }`}
          >
            <n.icon width={20} height={20} />
            {n.label}
          </button>
        ))}
      </nav>
    </div>
  );
}
