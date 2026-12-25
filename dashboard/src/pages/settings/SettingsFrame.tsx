import { Link } from "@tanstack/react-router";
import type { ReactNode } from "react";
import { canControl } from "../../shell/controls";
import { useMe } from "../../shell/MeContext";
import { cx, PageHeader } from "../../ui";

const PAGES = [
  { id: "display", label: "Display", to: "/settings/display" },
  { id: "access", label: "Access", to: "/settings/access" },
] as const;

interface SettingsFrameProps {
  page: (typeof PAGES)[number]["id"];
  /** One line under the heading: what this page does. */
  lead: ReactNode;
  /** Beside the heading: the page's own action. */
  action?: ReactNode;
  children: ReactNode;
}

/**
 * The frame of the Settings pages: the heading, and the sub-navigation. Display is everyone's;
 * Access is listed for the owner acting as themselves only, because it is about other people.
 */
export function SettingsFrame({ page, lead, action, children }: SettingsFrameProps) {
  const me = useMe();
  const pages = PAGES.filter((entry) => entry.id !== "access" || canControl(me));
  const current = PAGES.find((entry) => entry.id === page)!;
  return (
    <div className="flex flex-col gap-gap p-pad">
      <PageHeader title={current.label} lead={lead} actions={action} />
      {pages.length > 1 && (
        <nav aria-label="Settings" className="flex gap-1 overflow-x-auto overflow-y-hidden shadow-[inset_0_-1px_0_var(--sv-line)]">
          {pages.map((entry) => (
            <Link
              key={entry.id}
              to={entry.to}
              aria-current={entry.id === page ? "page" : undefined}
              className={cx("inline-flex h-control shrink-0 items-center border-b-2 px-3 text-ui whitespace-nowrap", entry.id === page ? "border-text font-semibold text-text" : "border-transparent text-muted hover:text-text")}
            >
              {entry.label}
            </Link>
          ))}
        </nav>
      )}
      {children}
    </div>
  );
}
