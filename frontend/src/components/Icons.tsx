import type { ReactNode, SVGProps } from "react";

type P = SVGProps<SVGSVGElement>;
const base = (children: ReactNode) => (p: P) => (
  <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth={1.8} strokeLinecap="round" strokeLinejoin="round" width={18} height={18} {...p}>
    {children}
  </svg>
);

export const ChatIcon = base(<path d="M21 12a8 8 0 0 1-11.6 7.1L4 20l1-4.6A8 8 0 1 1 21 12Z" />);
export const DocIcon = base(<><path d="M14 3H7a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h10a2 2 0 0 0 2-2V8Z" /><path d="M14 3v5h5M9 13h6M9 17h4" /></>);
export const ChartIcon = base(<><path d="M4 20V10M10 20V4M16 20v-7M22 20H2" /></>);
export const UsersIcon = base(<><circle cx="9" cy="8" r="3.5" /><path d="M2.5 20a6.5 6.5 0 0 1 13 0M16 4.5a3.5 3.5 0 0 1 0 7M18 14.5a6.5 6.5 0 0 1 3.5 5.5" /></>);
export const SunIcon = base(<><circle cx="12" cy="12" r="4" /><path d="M12 2v2M12 20v2M4.9 4.9l1.4 1.4M17.7 17.7l1.4 1.4M2 12h2M20 12h2M4.9 19.1l1.4-1.4M17.7 6.3l1.4-1.4" /></>);
export const MoonIcon = base(<path d="M21 12.8A9 9 0 1 1 11.2 3a7 7 0 0 0 9.8 9.8Z" />);
export const SendIcon = base(<path d="m5 12 15-8-6 16-2.5-6.5L5 12Z" />);
export const PlusIcon = base(<path d="M12 5v14M5 12h14" />);
export const TrashIcon = base(<><path d="M4 7h16M10 11v6M14 11v6M6 7l1 13h10l1-13M9 7V4h6v3" /></>);
export const UploadIcon = base(<><path d="M12 16V4M7 9l5-5 5 5" /><path d="M4 16v3a1 1 0 0 0 1 1h14a1 1 0 0 0 1-1v-3" /></>);
export const LogoutIcon = base(<><path d="M15 4h4a1 1 0 0 1 1 1v14a1 1 0 0 1-1 1h-4M10 17l5-5-5-5M15 12H3" /></>);
export const RefreshIcon = base(<><path d="M20 11a8 8 0 0 0-14.9-3M4 4v4h4M4 13a8 8 0 0 0 14.9 3M20 20v-4h-4" /></>);
export const StopIcon = base(<rect x="6" y="6" width="12" height="12" rx="2" />);
export const CloseIcon = base(<path d="M6 6l12 12M18 6 6 18" />);
export const MenuIcon = base(<path d="M4 6h16M4 12h16M4 18h16" />);
export const HistoryIcon = base(<><path d="M3 12a9 9 0 1 0 3-6.7L3 8" /><path d="M3 3v5h5M12 7v5l3.5 2" /></>);
export const SearchIcon = base(<><circle cx="11" cy="11" r="7" /><path d="m20 20-3.5-3.5" /></>);
export const CheckIcon = base(<path d="m4.5 12.5 5 5 10-11" />);
export const ShieldIcon = base(<><path d="M12 3l7 3v5c0 4.5-3 8-7 10-4-2-7-5.5-7-10V6Z" /><path d="m9 12 2 2 4-4" /></>);

export function Logo({ className = "" }: { className?: string }) {
  return (
    <div className={`flex items-center gap-2 ${className}`}>
      <div className="grid h-9 w-9 place-items-center rounded-lg bg-brand text-white">
        <DocIcon width={16} height={16} />
      </div>
      <div className="leading-tight">
        <div className="text-[15px] font-bold tracking-tight">Enterprise RAG</div>
        <div className="text-[11px] text-slate-500 dark:text-slate-400">Knowledge assistant</div>
      </div>
    </div>
  );
}
