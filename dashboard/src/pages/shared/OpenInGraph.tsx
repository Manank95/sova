import { Link } from "@tanstack/react-router";
import type { GraphNodeType } from "../../api/types";
import { useMe } from "../../shell/MeContext";
import { cx, Icon } from "../../ui";

/** The section the graph needs to start from a node of this type (the server's own rule). */
const NEEDS: Record<GraphNodeType, string> = { event: "news", entity: "news", theme: "themes", prediction: "calls" };

/** A link among a page's actions, the size and look of a secondary button. */
export const ACTION_LINK = "inline-flex h-control shrink-0 items-center gap-2 rounded-control border border-line bg-surface px-control-x text-ui font-semibold whitespace-nowrap hover:border-muted hover:bg-raised";

interface OpenInGraphProps {
  type: GraphNodeType;
  id: string;
  /** Compact: a short link inside a table row or a dense line. */
  compact?: boolean;
  /** Drawn as a button, for a page's own actions. */
  button?: boolean;
  className?: string;
}

/** "Open in graph": the ego network around this event, entity, theme or call (M6). Not shown
 * to a viewer whose sections do not cover the node, since the graph would refuse it. */
export function OpenInGraph({ type, id, compact = false, button = false, className }: OpenInGraphProps) {
  const me = useMe();
  if (!me.sections.includes(NEEDS[type])) return null;
  return (
    <Link
      to="/graph"
      search={{ type, id }}
      onClick={(event) => event.stopPropagation()}
      className={cx(button ? ACTION_LINK : "inline-flex items-center gap-1 text-accent underline underline-offset-2", !button && (compact ? "text-data whitespace-nowrap" : "text-ui"), className)}
    >
      {!compact && <Icon name="graph" size={button ? 16 : 14} />}
      {compact ? "graph" : "Open in graph"}
    </Link>
  );
}
