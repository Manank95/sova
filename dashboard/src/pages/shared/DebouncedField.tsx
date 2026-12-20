import { useEffect, useRef, useState } from "react";
import { TextField } from "../../ui";

interface DebouncedFieldProps {
  label: string;
  /** The committed value (from the address). */
  value: string;
  /** Called once typing has paused. */
  onCommit: (value: string) => void;
  placeholder?: string;
  type?: "text" | "search";
  className?: string;
}

const PAUSE_MS = 350;

/** A filter field that writes to the address after typing pauses, not on every key. */
export function DebouncedField({ label, value, onCommit, placeholder, type = "text", className }: DebouncedFieldProps) {
  const [draft, setDraft] = useState(value);
  // The address changed from outside (Back, a link, "Clear filters").
  const [seen, setSeen] = useState(value);
  if (seen !== value) {
    setSeen(value);
    setDraft(value);
  }
  // The latest callback, so a parent re-render does not restart the pause.
  const commit = useRef(onCommit);
  commit.current = onCommit;
  useEffect(() => {
    if (draft.trim() === value) return;
    const timer = setTimeout(() => commit.current(draft.trim()), PAUSE_MS);
    return () => clearTimeout(timer);
  }, [draft, value]);
  return <TextField label={label} value={draft} onChange={setDraft} placeholder={placeholder} type={type} className={className} />;
}
