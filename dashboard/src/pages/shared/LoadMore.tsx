import { Button } from "../../ui";

interface LoadMoreProps {
  /** Rows on screen so far. */
  shown: number;
  /** What the rows are: "decisions". */
  noun: string;
  hasMore: boolean;
  loading: boolean;
  onMore: () => void;
}

/** The foot of a paged list: how many rows are shown and a button for the next page. */
export function LoadMore({ shown, noun, hasMore, loading, onMore }: LoadMoreProps) {
  return (
    <div className="flex flex-wrap items-center justify-between gap-3 border-t border-line px-pad py-item text-data text-muted">
      <span>
        {shown} {noun} shown{hasMore ? "" : ", that is all of them"}
      </span>
      {hasMore && (
        <Button onClick={onMore} disabled={loading}>
          {loading ? "Loading" : "Load more"}
        </Button>
      )}
    </div>
  );
}
