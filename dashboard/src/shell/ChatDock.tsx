import { EmptyState, IconButton } from "../ui";

interface ChatDockProps {
  onClose: () => void;
}

/**
 * The chat dock's place in the shell. Beside the page from 1440 px, an overlay panel below
 * that, full screen on a phone. Rendered only for a viewer whose plan includes chat.
 */
export function ChatDock({ onClose }: ChatDockProps) {
  return (
    <aside
      aria-label="Chat"
      className="fixed inset-0 z-30 flex flex-col border-line bg-surface shadow-overlay sm:top-bar sm:left-auto sm:w-dock sm:border-l xl:static xl:z-auto xl:shrink-0 xl:shadow-none"
    >
      <header className="flex min-h-row items-center border-b border-line py-1 pr-1 pl-pad">
        <h2 className="m-0 flex-1 text-ui font-semibold">Chat</h2>
        <IconButton icon="close" label="Close chat" onClick={onClose} />
      </header>
      <EmptyState compact={false} icon="chat" title="Chat arrives in milestone M3">
        It will answer questions about the book, the calls and the reports, and cite the rows it read. Nothing here talks to a
        model yet.
      </EmptyState>
    </aside>
  );
}
