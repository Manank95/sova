import { useQuery } from "@tanstack/react-query";
import { Outlet } from "@tanstack/react-router";
import { useEffect, useState } from "react";
import { meQuery } from "../api/queries";
import type { Me } from "../api/types";
import { SkeletonRows } from "../ui";
import { AuditDrawer } from "./AuditDrawer";
import { BootError } from "./BootError";
import { ChatDock } from "./ChatDock";
import { ControlsProvider } from "./controls";
import { MeContext } from "./MeContext";
import { chatEnabled } from "./nav";
import { BottomTabs, Rail, TopNav } from "./Nav";
import { Palette } from "./Palette";
import { TopBar } from "./TopBar";
import { useActivityFeed } from "./useActivityFeed";
import { ViewAsBanner } from "./ViewAsBanner";

function isTyping(target: EventTarget | null): boolean {
  return target instanceof HTMLElement && (target.isContentEditable || /^(INPUT|TEXTAREA|SELECT)$/.test(target.tagName));
}

/** Opens the palette on Cmd/Ctrl+K anywhere, and on "/" when no field has focus. */
function usePaletteShortcut(open: () => void) {
  useEffect(() => {
    const onKey = (event: KeyboardEvent) => {
      const combo = (event.metaKey || event.ctrlKey) && event.key.toLowerCase() === "k";
      const slash = event.key === "/" && !isTyping(event.target);
      if (combo || slash) {
        event.preventDefault();
        open();
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [open]);
}

function Frame({ me }: { me: Me }) {
  const [paletteOpen, setPaletteOpen] = useState(false);
  const [chatOpen, setChatOpen] = useState(false);
  const feed = useActivityFeed(me.viewing_as?.id ?? me.user.id);
  usePaletteShortcut(() => setPaletteOpen(true));

  return (
    <MeContext value={me}>
      <ControlsProvider>
      <div className="flex h-dvh flex-col bg-bg text-text">
        <a href="#page" className="sr-only focus:not-sr-only focus:absolute focus:z-50 focus:bg-surface focus:p-2">
          Skip to the page
        </a>
        <ViewAsBanner />
        <TopBar feed={feed} onSearch={() => setPaletteOpen(true)} onChat={() => setChatOpen((open) => !open)} />
        <TopNav />
        <div className="flex min-h-0 flex-1">
          <Rail />
          <main id="page" tabIndex={-1} className="min-w-0 flex-1 overflow-auto outline-none">
            <Outlet />
          </main>
          {chatEnabled(me) && chatOpen && <ChatDock onClose={() => setChatOpen(false)} />}
        </div>
        <BottomTabs onChat={() => setChatOpen((open) => !open)} />
      </div>
      <AuditDrawer />
      <Palette open={paletteOpen} onOpenChange={setPaletteOpen} />
      </ControlsProvider>
    </MeContext>
  );
}

/** The frame around every page. It needs to know the viewer before it can show anything. */
export function Shell() {
  const me = useQuery(meQuery);
  if (me.isPending) {
    return (
      <main className="mx-auto max-w-measure p-6">
        <SkeletonRows rows={6} label="Loading Sova" />
      </main>
    );
  }
  if (me.isError) return <BootError error={me.error} onRetry={() => void me.refetch()} />;
  return <Frame me={me.data} />;
}
