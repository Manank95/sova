/** The colours of a palette, drawn with that palette: the root attributes work on any element,
 * so nothing here repeats a colour value. */
export function PaletteSwatch({ palette, mode }: { palette: string; mode: string }) {
  return (
    <span data-palette={palette} data-mode={mode} aria-hidden="true" className="inline-flex h-4 w-8 shrink-0 overflow-hidden rounded-cell border border-line">
      <span className="flex-1 bg-bg" />
      <span className="flex-1 bg-text" />
      <span className="flex-1 bg-accent" />
    </span>
  );
}
