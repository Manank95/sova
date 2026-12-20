import { rootRouteId, useNavigate, useSearch } from "@tanstack/react-router";

export interface ChainRef {
  kind: string;
  id: string;
}

/** The rows the audit chain can start from, most specific first. */
const KINDS = ["fill", "order", "decision", "signal", "prediction", "lot", "position", "event"] as const;

/** The chain row an activity item, attention item or search hit points at, if any. */
export function chainRefOf(refs: Record<string, string> | null | undefined): ChainRef | null {
  if (!refs) return null;
  // An attention item carries {kind, id}; an activity item carries {fill: id, order: id}.
  if (refs.kind && refs.id) return (KINDS as readonly string[]).includes(refs.kind) ? { kind: refs.kind, id: refs.id } : null;
  for (const kind of KINDS) {
    const id = refs[kind];
    if (id) return { kind, id };
  }
  return null;
}

/** `kind:id` from the `chain` search param; null when absent or malformed. */
function parseChainParam(value: string | undefined): ChainRef | null {
  if (!value) return null;
  const colon = value.indexOf(":");
  if (colon <= 0 || colon === value.length - 1) return null;
  return { kind: value.slice(0, colon), id: value.slice(colon + 1) };
}

/** The chain the address names, and functions that change it without leaving the page. */
export function useChainParam(): { current: ChainRef | null; open: (kind: string, id: string) => void; close: () => void } {
  const navigate = useNavigate();
  const chain = useSearch({ from: rootRouteId, select: (search) => search.chain });
  // Opening adds a history entry (Back closes the drawer); closing replaces it, so Back
  // after a close leaves the page instead of reopening the drawer.
  const set = (value: string | undefined) => void navigate({ to: ".", search: (previous) => ({ ...previous, chain: value }), replace: value === undefined });
  return {
    current: parseChainParam(chain),
    open: (kind, id) => set(`${kind}:${id}`),
    close: () => set(undefined),
  };
}

/** What each chain row is called in a sentence. */
export const NOUN: Record<string, string> = {
  position: "position",
  lot: "lot",
  fill: "fill",
  order: "order",
  decision: "decision",
  signal: "signal",
  prediction: "call",
  event: "event",
};
