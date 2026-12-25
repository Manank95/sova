import { useQuery } from "@tanstack/react-query";
import { explainError } from "../../api/errors";
import { strategySpecQuery } from "../../api/queries";
import { EmptyState, ErrorState, SkeletonRows } from "../../ui";
import { Markdown } from "../../ui/lazy";

/** The strategy's own document, set for reading. */
export function SpecTab({ strategy, available }: { strategy: string; available: boolean }) {
  const { data, error, isPending, refetch } = useQuery({ ...strategySpecQuery(strategy), enabled: available });
  if (!available) {
    return (
      <EmptyState compact title="This strategy has no spec document">
        Specs live in <code>docs/strategies/</code> in the repository, one Markdown file per strategy.
      </EmptyState>
    );
  }
  if (isPending) return <SkeletonRows rows={8} label="Loading the spec" />;
  if (error) return <ErrorState compact explanation={explainError(error, "The spec")} onRetry={() => void refetch()} />;
  return (
    <article className="rounded-panel border border-line bg-surface [overflow-wrap:anywhere] px-pad py-6 sm:px-8">
      <p className="m-0 mb-4 font-data text-data text-muted">{data.path}</p>
      <Markdown source={data.markdown} />
    </article>
  );
}
