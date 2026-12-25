import { useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { graphSearchQuery } from "../../api/graph";
import type { GraphNeighborhood, GraphNodeType } from "../../api/types";
import { cx, Disclosure, InjectionFlag, Untrusted } from "../../ui";
import { DebouncedField } from "../shared/DebouncedField";
import { communityNames, communitySlots, NODE_TYPES, SHAPES, TYPE_LABEL } from "./model";

// Small pieces of the graph page: the type glyph, the legend and the start-node search.

/** The node type's shape, as the canvas draws it, in the current text colour. */
export function TypeGlyph({ type, className }: { type: GraphNodeType; className?: string }) {
  const shape = SHAPES[type];
  return (
    <svg viewBox="0 0 12 12" width="12" height="12" aria-hidden="true" className={cx("shrink-0", className)}>
      {shape === "circle" && <circle cx="6" cy="6" r="5" fill="currentColor" />}
      {shape === "square" && <rect x="1.5" y="1.5" width="9" height="9" fill="currentColor" />}
      {shape === "diamond" && <path d="M6 0.5 11.5 6 6 11.5 0.5 6z" fill="currentColor" />}
      {shape === "triangle" && <path d="M6 1 11.5 11H0.5z" fill="currentColor" />}
    </svg>
  );
}

function LineKey({ dashed = false, children }: { dashed?: boolean; children: string }) {
  return (
    <span className="inline-flex items-center gap-1.5">
      <svg width="22" height="6" aria-hidden="true">
        <line x1="0" y1="3" x2="22" y2="3" stroke="var(--sv-muted)" strokeWidth="2" strokeDasharray={dashed ? "4 3" : undefined} />
      </svg>
      {children}
    </span>
  );
}

/** What the marks mean: shape by kind, solid or dashed by who made the link; the groups that
 * share a colour are named one click away. */
export function Legend({ data, communities }: { data: GraphNeighborhood; communities: Record<string, number> | null }) {
  const types = NODE_TYPES.filter((type) => data.nodes.some((node) => node.type === type));
  const slots = communities ? communitySlots(communities) : null;
  const names = communities ? communityNames(data, communities) : null;
  const coloured = slots ? [...slots.entries()].filter(([, slot]) => slot >= 0).sort((a, b) => a[1] - b[1]) : [];
  const more = slots ? [...slots.values()].filter((slot) => slot < 0).length : 0;
  return (
    <div aria-label="Legend" role="group" className="flex flex-col gap-1 text-data text-muted">
      <div className="flex flex-wrap items-center gap-x-5 gap-y-1.5">
        {types.map((type) => (
          <span key={type} className="inline-flex items-center gap-1.5">
            <TypeGlyph type={type} />
            {TYPE_LABEL[type]}
          </span>
        ))}
        <LineKey>Link found by code</LineKey>
        <LineKey dashed>Link a model inferred</LineKey>
        <span>Bigger matters more</span>
      </div>
      {coloured.length > 0 && (
        <Disclosure summary={`Colours show ${coloured.length === 1 ? "one group" : `${coloured.length} groups`} of things linked closely to each other`}>
          <ul className="m-0 grid list-none gap-x-6 gap-y-1.5 p-0 sm:grid-cols-2">
            {coloured.map(([id, slot]) => {
              const named = names?.get(id);
              return (
                <li key={id} className="flex min-w-0 items-start gap-2">
                  <span aria-hidden="true" className="mt-1 size-2.5 shrink-0" style={{ background: `var(--sv-cat-${slot + 1})` }} />
                  <span className="flex min-w-0 flex-col items-start gap-0.5">
                    <Untrusted className="line-clamp-1 [overflow-wrap:anywhere]">{named?.label ?? ""}</Untrusted>
                    {named?.needs_human_review && <InjectionFlag />}
                  </span>
                </li>
              );
            })}
            {more > 0 && (
              <li className="flex items-start gap-2">
                <span aria-hidden="true" className="mt-1 size-2.5 shrink-0 bg-muted" />
                {more} smaller {more === 1 ? "group" : "groups"}
              </li>
            )}
          </ul>
          <p className="m-0 mt-2">Each group is named after its most linked member.</p>
        </Disclosure>
      )}
    </div>
  );
}

interface StartPickerProps {
  onPick: (type: GraphNodeType, id: string) => void;
  /** Compact: inside the toolbar, beside the other filters. */
  compact?: boolean;
}

/** Find a start node: entities by name or alias, events by headline, themes, calls, or a pasted id. */
export function StartPicker({ onPick, compact = false }: StartPickerProps) {
  const [text, setText] = useState("");
  const asks = text.trim().length >= 2;
  const found = useQuery({ ...graphSearchQuery(text.trim()), enabled: asks });
  const groups = asks ? (found.data?.groups ?? []) : [];
  return (
    <div className={cx("relative min-w-0", compact && "w-80 max-w-full")}>
      <DebouncedField label={compact ? "Start somewhere else" : "Search for a story, company, country, theme or call"} type="search" value={text} onCommit={setText} placeholder={compact ? "A name, a word or a symbol" : "A name, a headline word, a symbol or an id"} />
      {asks && (
        <div aria-label="Start nodes found" role="region" className={cx("z-20 mt-1 flex w-full flex-col rounded-control border border-line bg-surface p-1", compact && "absolute top-full left-0 w-96 max-w-[90vw] shadow-overlay")}>
          {found.isPending && <p className="m-0 px-2 py-1 text-data text-muted">Searching</p>}
          {found.isError && <p className="m-0 px-2 py-1 text-data text-muted">The search did not answer. Try again in a moment.</p>}
          {found.data && groups.length === 0 && <p className="m-0 px-2 py-1 text-data text-muted">Nothing found for "{text.trim()}".</p>}
          {(found.data?.notes ?? []).map((note) => (
            <p key={note} className="m-0 px-2 py-1 text-data text-muted">
              {note}
            </p>
          ))}
          {groups.map((group) => (
            <div key={group.kind} className="flex flex-col">
              <p className="m-0 px-2 pt-1 text-data font-semibold text-muted">{TYPE_LABEL[group.kind]}</p>
              <ul className="m-0 list-none p-0">
                {group.hits.map((hit) => (
                  <li key={hit.ref.id}>
                    <button
                      type="button"
                      onClick={() => {
                        setText("");
                        onPick(group.kind, hit.ref.id);
                      }}
                      className="flex w-full flex-col items-start gap-0.5 rounded-cell px-2 py-1 text-left hover:bg-raised"
                    >
                      <span className="flex min-w-0 items-center gap-1.5 text-ui">
                        <TypeGlyph type={group.kind} className="text-muted" />
                        <Untrusted className="[overflow-wrap:anywhere]">{hit.label}</Untrusted>
                      </span>
                      {hit.needs_human_review && <InjectionFlag />}
                      {hit.sublabel && <span className="text-data text-muted [overflow-wrap:anywhere]">{hit.sublabel}</span>}
                    </button>
                  </li>
                ))}
              </ul>
            </div>
          ))}
        </div>
      )}
    </div>
  );
}
