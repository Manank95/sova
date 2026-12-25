import { GLOSSARY, type GlossaryKey } from "./glossary";
import { Help } from "./Help";

/** A term of the product with its explanation one click away. */
export function Term({ id, children }: { id: GlossaryKey; children?: string }) {
  const entry = GLOSSARY[id];
  return (
    <span className="inline-flex items-center">
      {children ?? entry.name}
      <Help about={children ?? entry.name}>{entry.text}</Help>
    </span>
  );
}
