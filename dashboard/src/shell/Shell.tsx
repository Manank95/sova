import { useQuery } from "@tanstack/react-query";
import { Outlet, useRouterState } from "@tanstack/react-router";
import { lazy, Suspense, useEffect, useMemo, useState } from "react";
import { meQuery } from "../api/queries";
import type { Me } from "../api/types";
import { PHONE, useMediaQuery } from "../lib/useMediaQuery";
import { useTheme } from "../theme/ThemeProvider";
import { SkeletonRows } from "../ui";
import { AuditDrawer } from "./AuditDrawer";
import { BootError } from "./BootError";
import { ChatUiProvider, MODAL_CHAT, useChatUi } from "./chat/ChatUi";
import { ControlsProvider } from "./controls";
import { MeContext } from "./MeContext";
import { withPlan } from "./nav";
import { BottomTabs, Rail, TopNav } from "./Nav";
import { Palette } from "./Palette";
import { TopBar } from "./TopBar";
import { useActivityFeed } from "./useActivityFeed";
import { useDisplaySync } from "./useDisplaySync";
import { ViewAsBanner } from "./ViewAsBanner";

const Ticker = lazy(() => import("./ticker/Ticker"));
const ChatDock = lazy(() => import("./chat/Dock"));

/** The dock, once it has been opened. Its chunk loads on the first open and it stays mounted
 * after that, so closing it or changing page does not drop a draft. The /chat page shows the
 * same conversation in full, so the dock stays out of its way. */
function Dock() {
  const chat = useChatUi();
  const onChatPage = useRouterState({ select: (state) => state.location.pathname === "/chat" });
  if (!chat.mounted || onChatPage) return null;
  return (
    <div className="contents print:hidden">
      <Suspense fallback={null}>
        <ChatDock />
      </Suspense>
    </div>
  );
}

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

/**
 * Everything inside the providers. While the chat dock covers the screen (under 1024 px) the
 * rest of the shell is `inert`: it cannot be focused, clicked or read by a screen reader, so
 * the dock is a modal dialog in fact and not only in looks. Menus and dialogs the dock opens
 * are portalled to the body, outside these wrappers, and keep working.
 */
function Layout({ me, feed }: { me: Me; feed: ReturnType<typeof useActivityFeed> }) {
  const [paletteOpen, setPaletteOpen] = useState(false);
  usePaletteShortcut(() => setPaletteOpen(true));
  useDisplaySync(me);
  // The ticker needs the news section, is off on a phone (plan §6.7) and can be switched off
  // in Settings, Display. Its strip has a fixed height from the first frame, so the page does
  // not move when the chunk and the headlines arrive.
  const phone = useMediaQuery(PHONE);
  const { theme } = useTheme();
  const ticker = me.sections.includes("news") && theme.ticker === "on" && !phone;
  const chat = useChatUi();
  const onChatPage = useRouterState({ select: (state) => state.location.pathname === "/chat" });
  const covered = useMediaQuery(MODAL_CHAT) && chat.open && !onChatPage;

  return (
    <>
      <div className="flex h-dvh flex-col bg-bg text-text print:block print:h-auto">
        <a href="#page" inert={covered} className="sr-only focus:not-sr-only focus:absolute focus:z-50 focus:bg-surface focus:p-2">
          Skip to the page
        </a>
        {/* Everything but the page is left out of a printout. */}
        <div inert={covered} className="contents print:hidden">
          <ViewAsBanner />
          <TopBar feed={feed} onSearch={() => setPaletteOpen(true)} />
          <TopNav />
        </div>
        <div className="relative flex min-h-0 flex-1 print:block">
          <div inert={covered} className="contents print:hidden">
            <Rail />
          </div>
          {/* A container, so a page can lay out on its own width when the chat dock takes some. */}
          <main id="page" tabIndex={-1} inert={covered} className="@container min-w-0 flex-1 overflow-auto outline-none print:overflow-visible">
            <Outlet />
          </main>
          <Dock />
        </div>
        {ticker && (
          <div inert={covered} className="h-8 shrink-0 border-t border-line bg-surface print:hidden">
            <Suspense fallback={null}>
              <Ticker />
            </Suspense>
          </div>
        )}
        <div inert={covered} className="contents print:hidden">
          <BottomTabs />
        </div>
      </div>
      <AuditDrawer />
      <Palette open={paletteOpen} onOpenChange={setPaletteOpen} />
    </>
  );
}

function Frame({ me }: { me: Me }) {
  const feed = useActivityFeed(me.viewing_as?.id ?? me.user.id);
  return (
    <MeContext value={me}>
      <ControlsProvider>
        <ChatUiProvider me={me}>
          <Layout me={me} feed={feed} />
        </ChatUiProvider>
      </ControlsProvider>
    </MeContext>
  );
}

/** The frame around every page. It needs to know the viewer before it can show anything. */
export function Shell() {
  const me = useQuery(meQuery);
  const viewer = useMemo(() => (me.data ? withPlan(me.data) : null), [me.data]);
  if (me.isPending) {
    return (
      <main className="mx-auto max-w-measure p-6">
        <SkeletonRows rows={6} label="Loading Sova" />
      </main>
    );
  }
  if (me.isError) return <BootError error={me.error} onRetry={() => void me.refetch()} />;
  return <Frame me={viewer ?? me.data} />;
}
