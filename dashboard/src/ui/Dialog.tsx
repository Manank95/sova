import * as RadixDialog from "@radix-ui/react-dialog";
import { useId, useState, type ReactNode } from "react";
import { Button, IconButton } from "./Button";
import { cx } from "./cx";

const OVERLAY = "fixed inset-0 z-40 bg-bg/70 data-[state=open]:animate-fade-in";

interface DialogProps {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  title: string;
  description?: ReactNode;
  /** Hide the title visually (a command palette); it is still announced. */
  hideTitle?: boolean;
  /** Pin the dialog near the top instead of centring it. */
  top?: boolean;
  children: ReactNode;
}

/** A modal dialog: focus is trapped, Escape closes, focus returns to the trigger. */
export function Dialog({ open, onOpenChange, title, description, hideTitle = false, top = false, children }: DialogProps) {
  return (
    <RadixDialog.Root open={open} onOpenChange={onOpenChange}>
      <RadixDialog.Portal>
        <RadixDialog.Overlay className={OVERLAY} />
        <RadixDialog.Content
          aria-describedby={description ? undefined : ""}
          className={cx(
            "fixed left-1/2 z-50 flex max-h-[85dvh] w-[min(32rem,calc(100vw-1.5rem))] -translate-x-1/2 flex-col rounded-panel border border-line bg-surface shadow-overlay data-[state=open]:animate-fade-in",
            top ? "top-[12dvh]" : "top-1/2 -translate-y-1/2",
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
              <IconButton icon="close" label="Close" />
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
  children: ReactNode;
}

/** The right-side detail drawer: opens over the page; a full-screen sheet on a phone. */
export function Drawer({ open, onOpenChange, title, description, children }: DrawerProps) {
  return (
    <RadixDialog.Root open={open} onOpenChange={onOpenChange}>
      <RadixDialog.Portal>
        <RadixDialog.Overlay className={OVERLAY} />
        <RadixDialog.Content
          aria-describedby={description ? undefined : ""}
          className="fixed inset-0 z-50 flex flex-col bg-surface shadow-overlay data-[state=open]:animate-slide-in sm:left-auto sm:w-[min(40rem,90vw)] sm:border-l sm:border-line lg:w-drawer"
        >
          <header className="flex items-start gap-gap border-b border-line p-pad">
            <div className="min-w-0 flex-1">
              <RadixDialog.Title className="m-0 text-body font-semibold break-words">{title}</RadixDialog.Title>
              {description && (
                <RadixDialog.Description className="m-0 mt-0.5 text-ui text-muted">{description}</RadixDialog.Description>
              )}
            </div>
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

interface ConfirmDialogProps {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  title: string;
  /** What will happen, in one or two sentences. */
  description: ReactNode;
  /** The verb on the button, the same one the trigger used: "Pause strategy". */
  confirmLabel: string;
  danger?: boolean;
  /** Receives the trimmed reason; it is recorded in the audit log with the action. */
  onConfirm: (reason: string) => void;
}

/** Every owner action goes through this: nothing happens without a recorded reason. */
export function ConfirmDialog({ open, onOpenChange, title, description, confirmLabel, danger = false, onConfirm }: ConfirmDialogProps) {
  const [reason, setReason] = useState("");
  const fieldId = useId();
  const valid = reason.trim().length >= MIN_REASON;
  const close = (next: boolean) => {
    if (!next) setReason("");
    onOpenChange(next);
  };
  return (
    <Dialog open={open} onOpenChange={close} title={title} description={description}>
      <form
        className="flex flex-col gap-gap p-pad"
        onSubmit={(event) => {
          event.preventDefault();
          if (!valid) return;
          onConfirm(reason.trim());
          close(false);
        }}
      >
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
          className="rounded-control border border-line bg-bg p-2 text-ui text-text"
        />
        <p id={`${fieldId}-help`} className="m-0 text-data text-muted">
          Recorded in the audit log with this action.
        </p>
        <div className="flex justify-end gap-2">
          <Button variant="ghost" onClick={() => close(false)}>
            Cancel
          </Button>
          <Button type="submit" variant={danger ? "danger" : "primary"} disabled={!valid}>
            {confirmLabel}
          </Button>
        </div>
      </form>
    </Dialog>
  );
}
