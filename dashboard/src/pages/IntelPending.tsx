import { EmptyState } from "../ui";
import { IntelFrame } from "./intel/IntelFrame";

const COPY = {
  graph: { title: "The graph arrives in M6", body: "Start from an event, entity, theme or call and walk up to three hops, with computed and inferred edges drawn differently. Until then, a theme page lists its events and history links, and any row opens its audit chain." },
  map: { title: "The map arrives in M6", body: "A heat map of events by country, and flows only where the stored data supports them. Until then, the news stream can be filtered by country." },
} as const;

/** Graph and Map: honest placeholders inside the Intelligence frame, no sample data. */
export default function IntelPending({ page }: { page: keyof typeof COPY }) {
  return (
    <IntelFrame page={page}>
      <EmptyState icon="intelligence" title={COPY[page].title}>
        {COPY[page].body}
      </EmptyState>
    </IntelFrame>
  );
}
