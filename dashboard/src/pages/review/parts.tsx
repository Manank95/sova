import type { ReactNode } from "react";
import type { FactBlock, ReviewModelText } from "../../api/types";
import { KeyValueTree, Untrusted } from "../../ui";

// Pieces the weekly review's screens share (M5). Everything the reviewer MODEL wrote is shown
// as plain text, isolated, wrapped anywhere; the figures are Sova's own code's.

export const WRAP = "[overflow-wrap:anywhere]";

/** A labelled block of model-written text. Nothing is rendered for empty text. */
export function ModelText({ label, text }: { label: string; text: string | null | undefined }) {
  if (!text) return null;
  return (
    <div className="min-w-0">
      <p className="m-0 text-data text-muted">{label}</p>
      <p className={`m-0 text-ui ${WRAP}`}>
        <Untrusted>{text}</Untrusted>
      </p>
    </div>
  );
}

/** The reviewer's own words about a draft: what it saw, the change, what should move. */
export function ReviewerWords({ model, rationale }: { model?: ReviewModelText; rationale?: boolean }) {
  if (!model) return null;
  const any = model.problem || model.change || model.expected_effect || model.rationale;
  if (!any) return null;
  return (
    <section aria-label="The reviewer's words" className="flex flex-col gap-1.5 rounded-control border border-line p-2">
      <p className="m-0 text-data text-muted">Written by the weekly reviewer model. Shown as plain text; the figures it rests on are below and are Sova's own.</p>
      <ModelText label="What it observed" text={model.problem} />
      <ModelText label="The change, in one sentence" text={model.change} />
      <ModelText label="What it expects to move" text={model.expected_effect} />
      {rationale && <ModelText label="Why" text={model.rationale} />}
    </section>
  );
}

/** The code-computed figures a draft cites, one block per fact. */
export function Facts({ facts, open = false }: { facts: readonly FactBlock[] | undefined; open?: boolean }) {
  const list = facts ?? [];
  if (list.length === 0) return <p className="m-0 text-data text-muted">No figures were cited.</p>;
  return (
    <details open={open} className="rounded-control border border-line">
      <summary className="cursor-pointer px-2 py-1 text-ui">
        The figures it rests on ({list.length}, computed by Sova&apos;s code)
      </summary>
      <ul className="m-0 flex list-none flex-col gap-2 p-2">
        {list.map((fact) => (
          <li key={fact.key} className="flex min-w-0 flex-col gap-1">
            <p className={`m-0 text-ui ${WRAP}`}>
              <code className="font-data text-data">{fact.key}</code> <span className="text-muted">{fact.label}</span>
            </p>
            <KeyValueTree value={fact.figures ?? {}} label={`Figures of ${fact.key}`} />
          </li>
        ))}
      </ul>
    </details>
  );
}

/** A note in our words, with an icon-less frame. */
export function Note({ children }: { children: ReactNode }) {
  return <p className="m-0 max-w-measure text-data text-muted">{children}</p>;
}

export const signed = (value: number | null | undefined, digits = 2): string =>
  value === null || value === undefined ? "none" : `${value > 0 ? "+" : value < 0 ? "\u2212" : ""}${Math.abs(value).toFixed(digits)}`;

export const plain = (value: number | null | undefined, digits = 2): string => (value === null || value === undefined ? "none" : value.toFixed(digits));
