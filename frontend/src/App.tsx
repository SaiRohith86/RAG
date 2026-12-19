import { useEffect, useState, type ComponentType, type SVGProps } from "react";
import { useAuth } from "./auth";
import { ChartIcon, ChatIcon, DocIcon, Logo, LogoutIcon } from "./components/Icons";
import { ThemeToggle } from "./components/ThemeToggle";
import AdminPage from "./pages/AdminPage";
import ChatPage from "./pages/ChatPage";
import DocumentsPage from "./pages/DocumentsPage";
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
  const slow = useSlowFlag(loading);

  if (loading) {
    return (
      <div className="grid h-full place-items-center p-6">
        <div className="w-full max-w-sm space-y-4 text-center">
          <div className="space-y-2" aria-label="Loading">
            <div className="mx-auto h-10 w-40 animate-pulse rounded-lg bg-slate-200 dark:bg-slate-800" />
            <div className="h-4 animate-pulse rounded bg-slate-100 dark:bg-slate-800" />
            <div className="h-4 animate-pulse rounded bg-slate-100 dark:bg-slate-800" />
          </div>
          <p className="text-sm text-slate-500">Loading your workspace…</p>
          {slow && <WakingNotice />}
        </div>
      </div>
    );
  }
  if (!user) return <LoginPage />;

  const isAdmin = user.role === "admin";
  const current = page === "admin" && !isAdmin ? "chat" : page;
  const initials = (user.full_name || user.email).slice(0, 2).toUpperCase();

  return (
    <div className="flex h-full flex-col">
      <header className="flex h-14 shrink-0 items-center gap-4 border-b border-slate-200 bg-white px-4 dark:border-slate-800 dark:bg-slate-900">
        <Logo />
        <nav className="ml-4 flex gap-1">
          {NAV.filter((n) => !n.admin || isAdmin).map((n) => (
            <button
              key={n.id}
              onClick={() => go(n.id)}
              className={`flex items-center gap-2 rounded-lg px-3 py-1.5 text-sm font-medium transition ${
                current === n.id
                  ? "bg-indigo-50 text-indigo-700 dark:bg-indigo-500/15 dark:text-indigo-300"
                  : "text-slate-600 hover:bg-slate-100 dark:text-slate-400 dark:hover:bg-slate-800"
              }`}
            >
              <n.icon width={16} height={16} />
              <span className="hidden sm:inline">{n.label}</span>
            </button>
          ))}
        </nav>
        <div className="ml-auto flex items-center gap-2">
          <ThemeToggle />
          <div className="hidden items-center gap-2 border-l border-slate-200 pl-3 sm:flex dark:border-slate-700">
            <div className="grid h-8 w-8 place-items-center rounded-full bg-slate-200 text-xs font-semibold dark:bg-slate-700">{initials}</div>
            <div className="leading-tight">
              <div className="max-w-[12rem] truncate text-sm font-medium">{user.full_name || user.email}</div>
              <div className="text-[11px] capitalize text-slate-500">{user.role}</div>
            </div>
          </div>
          <button onClick={logout} className="rounded-lg p-2 text-slate-500 hover:bg-slate-100 hover:text-slate-900 dark:hover:bg-slate-800 dark:hover:text-white" title="Sign out">
            <LogoutIcon />
          </button>
        </div>
      </header>
      <main className="min-h-0 flex-1">
        {current === "chat" && <ChatPage />}
        {current === "documents" && <DocumentsPage />}
        {current === "admin" && <AdminPage />}
      </main>
    </div>
  );
}
