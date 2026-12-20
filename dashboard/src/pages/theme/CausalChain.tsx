/** The analysis' causal chain as connected steps, in the order the analyst gave them.
 * Model-written and quoting headlines: text only. */
export function CausalChain({ steps }: { steps: readonly string[] }) {
  return (
    <ol aria-label="Causal chain" className="m-0 list-none p-0">
      {steps.map((step, index) => (
        <li key={index} className="relative pb-3 pl-6 last:pb-0">
          {index < steps.length - 1 && <span aria-hidden="true" className="absolute top-3 bottom-0 left-[5px] w-px bg-line" />}
          <span aria-hidden="true" className="absolute top-1 left-0 size-[11px] rounded-full border-2 border-muted bg-surface" />
          <p className="m-0 text-ui break-words">{step}</p>
        </li>
      ))}
    </ol>
  );
}
