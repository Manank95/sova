import type { ReactNode } from "react";

type Json = unknown;

function isRecord(value: Json): value is Record<string, Json> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

function Leaf({ value }: { value: Json }): ReactNode {
  if (value === null || value === undefined) return <span className="text-muted">not set</span>;
  if (typeof value === "boolean") return value ? "yes" : "no";
  if (typeof value === "number") return String(value);
  // A stored string can carry a direction override; isolated, it cannot reorder what is beside it.
  if (typeof value === "string") return value === "" ? <span className="text-muted">empty</span> : <bdi>{value}</bdi>;
  return JSON.stringify(value);
}

const scalarList = (value: Json): value is Json[] => Array.isArray(value) && value.every((item) => !isRecord(item) && !Array.isArray(item));

interface KeyValueTreeProps {
  /** A JSON object of settings. Values are shown as text, never as markup. */
  value: Record<string, Json>;
  /** Names the list for screen readers. */
  label?: string;
}

/** A settings object as an indented list of names and values, nested objects indented. */
export function KeyValueTree({ value, label }: KeyValueTreeProps) {
  const entries = Object.entries(value);
  if (entries.length === 0) return <p className="m-0 text-ui text-muted">No values are set.</p>;
  return (
    <dl aria-label={label} className="m-0 flex flex-col text-ui">
      {entries.map(([name, item]) => {
        const nested = isRecord(item) || (Array.isArray(item) && !scalarList(item));
        return (
          <div key={name} className={nested ? "border-b border-line py-1 last:border-b-0" : "flex flex-wrap items-baseline justify-between gap-x-4 border-b border-line py-1 last:border-b-0"}>
            <dt className="text-muted">{name.replace(/_/g, " ")}</dt>
            <dd className={nested ? "m-0 mt-1 border-l border-line pl-3" : "m-0 min-w-0 text-right font-data break-words"}>
              {isRecord(item) ? (
                <KeyValueTree value={item} />
              ) : Array.isArray(item) && !scalarList(item) ? (
                <KeyValueTree value={Object.fromEntries(item.map((entry, index) => [String(index + 1), entry]))} />
              ) : Array.isArray(item) ? (
                item.length === 0 ? (
                  <span className="text-muted">none</span>
                ) : (
                  // Each entry isolated: one with a direction override cannot reverse the next.
                  item.map((entry, index) => (
                    <span key={index}>
                      {index > 0 && ", "}
                      <bdi>{String(entry)}</bdi>
                    </span>
                  ))
                )
              ) : (
                <Leaf value={item} />
              )}
            </dd>
          </div>
        );
      })}
    </dl>
  );
}
