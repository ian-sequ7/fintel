import type { ReactNode } from "react";

/** React twin of primitives/Panel.astro for islands that swap static content for live content. */
export default function PanelShell({
  title,
  foot,
  children,
  aside,
}: {
  title: string;
  foot?: string;
  children: ReactNode;
  aside?: ReactNode;
}) {
  return (
    <section className="bg-bg-surface border border-border rounded-md flex flex-col scroll-mt-20">
      <div className="flex items-center justify-between gap-2 px-3 py-1.5 border-b border-border">
        <div className="text-[11px] font-semibold uppercase tracking-wider text-text-secondary">{title}</div>
        <div className="text-[11px] text-text-secondary">{aside}</div>
      </div>
      <div className="px-3 py-2 flex-1 min-w-0">{children}</div>
      {foot && <div className="px-3 py-1 border-t border-border text-[10px] text-text-secondary">{foot}</div>}
    </section>
  );
}
