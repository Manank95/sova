import { useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { graphSearchQuery } from "../../api/graph";
import type { GraphNeighborhood, GraphNodeType } from "../../api/types";
import { cx, InjectionFlag, Untrusted } from "../../ui";
import { DebouncedField } from "../shared/DebouncedField";
import { COMMUNITY_COLOURS, communityNames, communitySlots, SHAPES, TYPE_LABEL } from "./model";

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

/** What the marks mean: shape by type, colour by community, solid computed, dashed inferred. */
export function Legend({ data, communities }: { data: GraphNeighborhood; communities: Record<string, number> | null }) {
  const types = (["event", "entity", "theme", "prediction"] as const).filter((type) => data.nodes.some((node) => node.type === type));
  const slots = communities ? communitySlots(communities) : null;
  const names = communities ? communityNames(data, communities) : null;
  const coloured = slots ? [...slots.entries()].filter(([, slot]) => slot >= 0).sort((a, b) => a[1] - b[1]) : [];
  const more = slots ? [...slots.values()].filter((slot) => slot < 0).length : 0;
  return (
    <div aria-label="Legend" role="group" className="flex flex-col gap-1.5 text-data text-muted">
      <p className="m-0 flex flex-wrap items-center gap-x-3 gap-y-1">
        <span className="font-semibold text-text">Shape</span>
        {types.map((type) => (
          <span key={type} className="inline-flex items-center gap-1">
            <TypeGlyph type={type} className="text-muted" />
            {TYPE_LABEL[type]}
          </span>
        ))}
      </p>
      <p className="m-0 flex flex-wrap items-center gap-x-3 gap-y-1">
        <span className="font-semibold text-text">Links</span>
        <span className="inline-flex items-center gap-1">
          <svg width="22" height="6" aria-hidden="true">
            <line x1="0" y1="3" x2="22" y2="3" stroke="var(--sv-muted)" strokeWidth="2" />
          </svg>
          computed by code
        </span>
        <span className="inline-flex items-center gap-1">
          <svg width="22" height="6" aria-hidden="true">
            <line x1="0" y1="3" x2="22" y2="3" stroke="var(--sv-muted)" strokeWidth="2" strokeDasharray="4 3" />
          </svg>
          inferred by a model
        </span>
      </p>
      {coloured.length > 0 && (
        <p className="m-0 flex flex-wrap items-center gap-x-3 gap-y-1">
          <span className="font-semibold text-text">Colour</span>
          <span>clusters found in this view, named by their most linked node:</span>
          {coloured.map(([id, slot]) => {
            const named = names?.get(id);
            return (
              <span key={id} className="inline-flex min-w-0 flex-wrap items-center gap-1">
                <span className="inline-block size-2.5 shrink-0 rounded-full" style={{ background: `var(--sv-cat-${slot + 1})` }} />
                <Untrusted className="max-w-48 truncate">{named?.label ?? ""}</Untrusted>
                {named?.needs_human_review && <InjectionFlag />}
              </span>
            );
          })}
          {more > 0 && (
            <span className="inline-flex items-center gap-1">
              <span className="inline-block size-2.5 shrink-0 rounded-full bg-muted" />
              {more} smaller {more === 1 ? "cluster" : "clusters"}
            </span>
          )}
        </p>
      )}
      {coloured.length > COMMUNITY_COLOURS - 1 && <span className="sr-only">Colours repeat no more than {COMMUNITY_COLOURS} ways.</span>}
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
    <div className={cx("relative min-w-0", compact ? "sm:w-80" : "max-w-xl")}>
      <DebouncedField label={compact ? "Start somewhere else" : "Start from an event, entity, theme or call"} type="search" value={text} onCommit={setText} placeholder="a name, a headline word, a symbol, or an id" />
      {asks && (
        <div aria-label="Start nodes found" role="region" className={cx("z-20 mt-1 flex w-full flex-col rounded-control border border-line bg-raised p-1", compact && "absolute top-full left-0 w-96 max-w-[90vw] shadow-overlay")}>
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
                      className="flex w-full flex-col items-start gap-0.5 rounded-cell px-2 py-1 text-left hover:bg-surface"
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
