import * as RadixDialog from "@radix-ui/react-dialog";
import { useId, useRef, useState, type ReactNode } from "react";
import { Icon } from "./Icon";
import { Button, IconButton } from "./Button";
import { cx } from "./cx";
import { still, useGentleClose } from "./motion";

/** How long `fade-out` and `slide-out` take (styles/theme.css). */
const FADE_MS = 120;
const SLIDE_MS = 180;
const FADES = "data-[state=closed]:animate-fade-out data-[state=open]:animate-fade-in";
const OVERLAY = `fixed inset-0 z-40 bg-bg/70 ${FADES}`;

/** Which element had focus before each open dialog took it, keyed by the dialog's element. */
const openers = new WeakMap<Element, HTMLElement | null>();

/** The last element known to have opened a dialog from outside any dialog. */
let lastOpener: HTMLElement | null = null;

/** Set while something outside the dialogs (the chat dock) should take focus when the open
 * dialog closes, instead of the dialog's opener. Used once. */
let focusNext: (() => HTMLElement | null) | null = null;

/** The next dialog to close sends focus to `target` instead of back to its opener. */
export function focusAfterDialog(target: () => HTMLElement | null): void {
  focusNext = target;
}

/** Where focus goes when the element that opened a dialog is gone: the page's heading. */
export function focusPage(): void {
  const heading = document.querySelector<HTMLElement>("#page h1");
  const target = heading ?? document.querySelector<HTMLElement>("#page");
  if (!target) return;
  if (heading) heading.tabIndex = -1;
  target.focus();
}

/**
 * Focus handling shared by the dialog and the drawer. On open it remembers what had focus; if
 * that was inside another dialog (the palette, which is closing), it takes that dialog's own
 * opener instead. On close focus goes back there, or to the page heading when it is gone.
 */
function useFocusReturn(initialFocus?: (content: HTMLElement) => HTMLElement | null) {
  const opener = useRef<HTMLElement | null>(null);
  return {
    onOpenAutoFocus: (event: Event) => {
      const content = event.currentTarget as HTMLElement;
      const active = document.activeElement instanceof HTMLElement ? document.activeElement : null;
      const host = active?.closest('[role="dialog"]');
      // Focus already inside this dialog (an autofocused field) says nothing about the opener.
      const outside = active && !content.contains(active) ? active : null;
      const found = host && host !== content ? (openers.get(host) ?? null) : outside;
      // When the dialog that held focus has just been removed (the palette), focus is on the
      // body for a moment: the element that opened that dialog is the one to return to.
      opener.current = found && found !== document.body ? found : lastOpener;
      if (opener.current) lastOpener = opener.current;
      openers.set(content, opener.current);
      const first = initialFocus?.(content);
      if (first) {
        event.preventDefault();
        first.focus();
      }
    },
    onCloseAutoFocus: (event: Event) => {
      event.preventDefault();
      const claimed = focusNext?.();
      focusNext = null;
      if (claimed?.isConnected) {
        claimed.focus();
        return;
      }
      const target = opener.current;
      if (target && target.isConnected && target !== document.body) target.focus();
      else focusPage();
    },
  };
}

/** Closes the dialog it is inside, with the dialog's own exit. Wraps the button to press. */
export const DialogClose = RadixDialog.Close;

interface DialogProps {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  /** Usually text; a node when part of it is a name we did not write (`Untrusted`). */
  title: ReactNode;
  description?: ReactNode;
  /** Hide the title visually (a command palette); it is still announced. */
  hideTitle?: boolean;
  /** The search box: wider, and pinned near the top instead of centred. */
  top?: boolean;
  /** A signal-coloured frame: this dialog changes a safety limit. */
  guarded?: boolean;
  /** While true the dialog cannot be closed (a request is in flight): Escape, the overlay and
   * the close button do nothing. */
  locked?: boolean;
  /** The element that takes focus on open, found inside the dialog. Default: the first control. */
  initialFocus?: (content: HTMLElement) => HTMLElement | null;
  children: ReactNode;
}

/** A modal dialog: focus is trapped, Escape closes, focus returns to the trigger. A full-screen
 * sheet on a phone. */
export function Dialog({ open, onOpenChange, title, description, hideTitle = false, top = false, guarded = false, locked = false, initialFocus, children }: DialogProps) {
  const focus = useFocusReturn(initialFocus);
  const [shown, close] = useGentleClose(open, onOpenChange, top ? 0 : FADE_MS);
  return (
    <RadixDialog.Root open={shown} onOpenChange={(next) => (next ? onOpenChange(true) : locked ? undefined : void close())}>
      <RadixDialog.Portal>
        {/* The search box opens from a key, many times a day: it is there at once. */}
        <RadixDialog.Overlay className={cx("fixed inset-0 z-40 bg-bg/70", !top && FADES)} />
        <RadixDialog.Content
          {...focus}
          aria-describedby={description ? undefined : ""}
          className={cx(
            "fixed inset-0 z-50 flex flex-col bg-surface shadow-overlay",
            !top && FADES,
            "sm:inset-auto sm:left-1/2 sm:max-h-[85dvh] sm:-translate-x-1/2 sm:rounded-panel sm:border",
            guarded ? "border-t-4 border-signal sm:border-2 sm:border-t-4" : "sm:border-line",
            top ? "sm:top-[10dvh] sm:w-[min(46rem,calc(100vw-1.5rem))]" : "sm:top-1/2 sm:w-[min(34rem,calc(100vw-1.5rem))] sm:-translate-y-1/2",
          )}
        >
          <div className={cx(hideTitle ? "sr-only" : "flex items-start gap-gap border-b border-line p-pad")}>
            <div className="min-w-0 flex-1">
              <RadixDialog.Title className="m-0 text-body font-semibold">{title}</RadixDialog.Title>
              {description && (
                <RadixDialog.Description className="m-0 mt-1 text-ui text-muted">{description}</RadixDialog.Description>
              )}
            </div>
            <RadixDialog.Close asChild>
              <IconButton icon="close" label="Close" disabled={locked} />
            </RadixDialog.Close>
          </div>
          <div className="min-h-0 flex-1 overflow-auto">{children}</div>
        </RadixDialog.Content>
      </RadixDialog.Portal>
    </RadixDialog.Root>
  );
}

interface DrawerProps {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  title: string;
  description?: ReactNode;
  /** Controls in the header, before the close button. */
  actions?: ReactNode;
  children: ReactNode;
}

/** The right-side detail drawer: opens over the page; a full-screen sheet on a phone. */
export function Drawer({ open, onOpenChange, title, description, actions, children }: DrawerProps) {
  // Focus starts on Close, as it did before the header held other controls.
  const focus = useFocusReturn(actions ? (content) => content.querySelector<HTMLElement>("header button[aria-label='Close']") : undefined);
  const [shown, close] = useGentleClose(open, onOpenChange, SLIDE_MS);
  return (
    <RadixDialog.Root open={shown} onOpenChange={(next) => (next ? onOpenChange(true) : void close())}>
      <RadixDialog.Portal>
        <RadixDialog.Overlay className={OVERLAY} />
        <RadixDialog.Content
          {...focus}
          aria-describedby={description ? undefined : ""}
          className="fixed inset-0 z-50 flex flex-col bg-surface shadow-overlay data-[state=closed]:animate-slide-out data-[state=open]:animate-slide-in sm:left-auto sm:w-[min(40rem,90vw)] sm:border-l sm:border-line lg:w-drawer"
        >
          <header className="flex items-start gap-gap border-b border-line p-pad">
            <div className="min-w-0 flex-1">
              <RadixDialog.Title className="m-0 text-body font-semibold break-words">{title}</RadixDialog.Title>
              {description && (
                <RadixDialog.Description className="m-0 mt-0.5 text-ui text-muted">{description}</RadixDialog.Description>
              )}
            </div>
            {actions}
            <RadixDialog.Close asChild>
              <IconButton icon="close" label="Close" />
            </RadixDialog.Close>
          </header>
          <div className="min-h-0 flex-1 overflow-auto p-pad">{children}</div>
        </RadixDialog.Content>
      </RadixDialog.Portal>
    </RadixDialog.Root>
  );
}

const MIN_REASON = 3;
/** How long the button shows its tick before the dialog goes. */
const DONE_MS = 380;
const FIELD = "rounded-control border border-line bg-bg p-2 text-ui text-text";

interface ActionDialogProps {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  title: ReactNode;
  /** What will happen, in one or two sentences. */
  description: ReactNode;
  /** The verb on the button, the same one the trigger used: "Pause strategy". */
  confirmLabel: string;
  danger?: boolean;
  /** Extra fields or a current-to-new summary, shown above the reason. */
  children?: ReactNode;
  /** False while the extra fields are not valid yet. */
  ready?: boolean;
  /**
   * Receives the trimmed reason and this dialog's attempt key: one random id per opening,
   * the same on every retry, for the request's Idempotency-Key. A rejected promise keeps the
   * dialog open and shows the error's message.
   */
  onConfirm: (reason: string, attemptKey: string) => void | Promise<unknown>;
  /** Guarded dialogs only: the name the user must type before the button works. */
  typeToConfirm?: string;
  /**
   * Set when what the dialog showed at opening is no longer true (someone else changed it):
   * says what it is now. Submitting is off until the dialog is reopened on the new values.
   */
  stale?: ReactNode;
}

/** An error whose request may have reached the server: the retry must be the same request. */
function isUncertain(error: unknown): boolean {
  return typeof error === "object" && error !== null && "uncertain" in error && error.uncertain === true;
}

function ActionDialog({ open, onOpenChange, title, description, confirmLabel, danger = false, children, ready = true, onConfirm, typeToConfirm, stale: changed }: ActionDialogProps) {
  const [reason, setReason] = useState("");
  const [typed, setTyped] = useState("");
  const [busy, setBusy] = useState(false);
  const [done, setDone] = useState(false);
  const [failure, setFailure] = useState<string | null>(null);
  // After an attempt with no answer the fields are locked: the retry carries the same
  // Idempotency-Key, so it must carry the same body.
  const [frozen, setFrozen] = useState(false);
  // Once the request is out, what changes on the page is its own doing, not someone else's.
  const stale = busy || done ? undefined : changed;
  const attempt = useRef<string | null>(null);
  const fieldId = useId();
  const guarded = typeToConfirm !== undefined;
  const valid = !stale && ready && reason.trim().length >= MIN_REASON && (!guarded || typed === typeToConfirm);

  const close = (next: boolean) => {
    if (!next && busy) return;
    if (!next) {
      setFrozen(false);
      setReason("");
      setTyped("");
      setFailure(null);
      attempt.current = null;
    }
    onOpenChange(next);
  };
  const [shown, leave] = useGentleClose(open, close, FADE_MS);
  const submit = async () => {
    if (!valid || busy) return;
    attempt.current ??= crypto.randomUUID();
    setBusy(true);
    setFailure(null);
    try {
      await onConfirm(reason.trim(), attempt.current);
      setDone(true);
      if (!still()) await new Promise((next) => setTimeout(next, DONE_MS));
      await leave();
    } catch (error) {
      setFailure(error instanceof Error ? error.message : String(error));
      if (isUncertain(error)) setFrozen(true);
    } finally {
      setBusy(false);
      setDone(false);
    }
  };

  return (
    <Dialog
      open={shown}
      onOpenChange={close}
      title={title}
      description={description}
      guarded={guarded}
      locked={busy}
      // A confirm starts at the reason; a guarded dialog at its first field, the value to change.
      initialFocus={(content) => content.querySelector<HTMLElement>(guarded ? "form input, form select, form textarea" : "form textarea")}
    >
      <form
        className="flex flex-col gap-gap p-pad"
        onSubmit={(event) => {
          event.preventDefault();
          void submit();
        }}
      >
        {guarded && (
          <p className="m-0 flex items-center gap-1.5 text-ui font-semibold">
            <Icon name="warn" className="shrink-0 text-signal" />
            This changes a safety limit.
          </p>
        )}
        <fieldset disabled={frozen || busy} className="m-0 flex min-w-0 flex-col gap-gap border-0 p-0">
        {children}
        {stale && (
          <p role="alert" className="m-0 flex items-start gap-1.5 text-ui">
            <Icon name="warn" className="mt-0.5 shrink-0 text-signal" />
            <span>
              <span className="font-semibold">This changed since you opened the dialog.</span> {stale} Close this dialog and open it again to work from the current values.
            </span>
          </p>
        )}
        <label htmlFor={fieldId} className="text-ui font-semibold">
          Reason
        </label>
        <textarea
          id={fieldId}
          required
          minLength={MIN_REASON}
          maxLength={500}
          rows={3}
          value={reason}
          onChange={(event) => setReason(event.target.value)}
          aria-describedby={`${fieldId}-help`}
          className={FIELD}
        />
        <p id={`${fieldId}-help`} className="m-0 text-data text-muted">
          Recorded in the audit log with this action.
        </p>
        {guarded && (
          <>
            <label htmlFor={`${fieldId}-confirm`} className="text-ui font-semibold">
              Type <code>{typeToConfirm}</code> to confirm
            </label>
            <input
              id={`${fieldId}-confirm`}
              value={typed}
              onChange={(event) => setTyped(event.target.value)}
              autoComplete="off"
              spellCheck={false}
              className={cx(FIELD, "font-data")}
            />
          </>
        )}
        </fieldset>
        {frozen && (
          <p className="m-0 text-data text-muted">The fields are locked so that trying again sends exactly the same request, which the server applies at most once. To change anything, cancel and start again.</p>
        )}
        {failure && (
          <p role="alert" className="m-0 flex items-start gap-1.5 text-ui">
            <Icon name="fault" className="mt-0.5 shrink-0 text-fault" />
            {failure}
          </p>
        )}
        <div className="flex justify-end gap-2">
          <Button variant="ghost" disabled={busy} onClick={() => void leave()}>
            Cancel
          </Button>
          <Button type="submit" variant={danger || guarded ? "danger" : "primary"} disabled={!valid} state={done ? "done" : busy ? "working" : "idle"}>
            {confirmLabel}
          </Button>
        </div>
      </form>
    </Dialog>
  );
}

type ConfirmDialogProps = Omit<ActionDialogProps, "typeToConfirm">;

/** Every owner action goes through this: nothing happens without a recorded reason. */
export function ConfirmDialog(props: ConfirmDialogProps) {
  return <ActionDialog {...props} />;
}

interface GuardedDialogProps extends ConfirmDialogProps {
  /** The strategy or limit key the user must type back. */
  typeToConfirm: string;
}

/**
 * For the two changes that move a safety limit (allocation bounds, risk limits). It looks
 * different from an ordinary confirm on purpose: a signal-coloured frame, the words "This
 * changes a safety limit", and a name to type before the button works.
 */
export function GuardedDialog(props: GuardedDialogProps) {
  return <ActionDialog {...props} />;
}
