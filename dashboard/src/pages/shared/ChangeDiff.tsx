/** What a change replaced, one line per field that differs: `name: old → new`. Values are
 * shown as text. */
export function ChangeDiff({ before, after }: { before: Record<string, unknown> | null; after: Record<string, unknown> | null }) {
  const names = [...new Set([...Object.keys(before ?? {}), ...Object.keys(after ?? {})])];
  const show = (value: unknown) => (value === undefined || value === null ? "not set" : typeof value === "object" ? JSON.stringify(value) : String(value));
  const changed = names.filter((name) => show(before?.[name]) !== show(after?.[name]));
  if (changed.length === 0) return <span className="text-muted">no field changed</span>;
  return (
    <ul className="m-0 flex list-none flex-col gap-0.5 p-0 font-data text-data">
      {changed.map((name) => (
        <li key={name} className="break-words">
          <span className="text-muted">{name.replace(/_/g, " ")}:</span> {show(before?.[name])} <span aria-hidden="true">→</span>
          <span className="sr-only"> changed to </span> {show(after?.[name])}
        </li>
      ))}
    </ul>
  );
}
