import { createContext, useCallback, useContext, useEffect, useRef, useState, type ReactNode } from "react";
import { Button, IconButton } from "./Button";

/** One thing the toast offers to do: "Undo". It runs once and the toast goes. */
export interface ToastAction {
  label: string;
  run: () => void;
}

interface ToastMessage {
  id: number;
  text: string;
  action?: ToastAction;
}

type Push = (text: string, action?: ToastAction) => void;

const ToastContext = createContext<Push | null>(null);
const LIFETIME_MS = 5000;
/** A toast with an action stays longer: it has to be read and reached. */
const ACTION_LIFETIME_MS = 10000;

/**
 * Confirms that an action happened, in the action's own word ("Display reset"). A polite live
 * region, so a screen reader announces it without moving focus. Own code, not a library: a
 * toast is a list and a timer, and this keeps the first load light.
 */
export function ToastProvider({ children }: { children: ReactNode }) {
  const [messages, setMessages] = useState<ToastMessage[]>([]);
  const nextId = useRef(1);
  const timers = useRef(new Set<ReturnType<typeof setTimeout>>());

  const remove = useCallback((id: number) => {
    setMessages((current) => current.filter((message) => message.id !== id));
  }, []);
  const push = useCallback(
    (text: string, action?: ToastAction) => {
      const id = nextId.current++;
      setMessages((current) => [...current, { id, text, action }]);
      const timer = setTimeout(() => {
        timers.current.delete(timer);
        remove(id);
      }, action ? ACTION_LIFETIME_MS : LIFETIME_MS);
      timers.current.add(timer);
    },
    [remove],
  );
  useEffect(() => {
    const pending = timers.current;
    return () => pending.forEach(clearTimeout);
  }, []);

  return (
    <ToastContext value={push}>
      {children}
      <div
        role="status"
        aria-live="polite"
        className="pointer-events-none fixed right-3 bottom-14 z-50 flex w-[min(22rem,calc(100vw-1.5rem))] flex-col gap-2 sm:bottom-3"
      >
        {messages.map((message) => (
          <div
            key={message.id}
            className="pointer-events-auto flex animate-slide-in items-center gap-2 rounded-control border border-line bg-raised py-1 pr-1 pl-3 text-ui shadow-overlay"
          >
            <span className="flex-1">{message.text}</span>
            {message.action && (
              <Button
                variant="ghost"
                onClick={() => {
                  remove(message.id);
                  message.action!.run();
                }}
              >
                {message.action.label}
              </Button>
            )}
            <IconButton icon="close" label="Dismiss" onClick={() => remove(message.id)} />
          </div>
        ))}
      </div>
    </ToastContext>
  );
}

export function useToast(): Push {
  const push = useContext(ToastContext);
  if (!push) throw new Error("useToast needs a ToastProvider above it");
  return push;
}
