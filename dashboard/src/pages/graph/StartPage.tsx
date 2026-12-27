import { useQuery } from "@tanstack/react-query";
import type { ReactNode } from "react";
import { explainError } from "../../api/errors";
import { maturingCallsQuery, themesQuery } from "../../api/intel";
import type { GraphNodeType } from "../../api/types";
import { useMe } from "../../shell/MeContext";
import { ErrorState, Panel, SkeletonRows, Untrusted } from "../../ui";
import { NODE_TYPES, TYPE_LABEL, TYPE_MEANS } from "./model";
import { StartPicker, TypeGlyph } from "./parts";

const SHOWN = 6;

interface StartPageProps {
  onPick: (type: GraphNodeType, id: string) => void;
}

function Suggestions({ type, rows, onPick }: { type: GraphNodeType; rows: readonly { id: string; label: string; note: string }[]; onPick: StartPageProps["onPick"] }) {
  return (
    <ul className="m-0 flex list-none flex-col divide-y divide-line p-0">
      {rows.map((row) => (
        <li key={row.id}>
          <button type="button" onClick={() => onPick(type, row.id)} className="flex w-full items-start gap-3 px-pad py-item text-left hover:bg-raised">
            <TypeGlyph type={type} className="mt-1 text-muted" />
            <Untrusted className="line-clamp-2 min-w-0 flex-1 text-ui [overflow-wrap:anywhere]">{row.label}</Untrusted>
            <span className="shrink-0 text-data text-muted">{row.note}</span>
          </button>
        </li>
      ))}
    </ul>
  );
}

function Themes({ onPick }: StartPageProps) {
  const { data, error, isPending, refetch } = useQuery(themesQuery("active"));
  const rows = [...(data?.items ?? [])].sort((a, b) => b.events - a.events).slice(0, SHOWN);
  return (
    <Suggested title="Active themes" hint="Start here to see which stories, names and calls hang together" pending={isPending} error={error} onRetry={() => void refetch()} empty={rows.length === 0 ? "No theme is active now. Search above for an older one." : null}>
      <Suggestions type="theme" onPick={onPick} rows={rows.map((theme) => ({ id: theme.id, label: theme.title, note: `${theme.events} stories` }))} />
    </Suggested>
  );
}

function Calls({ onPick }: StartPageProps) {
  const { data, error, isPending, refetch } = useQuery(maturingCallsQuery(SHOWN));
  const rows = data?.items ?? [];
  return (
    <Suggested title="Calls due next" hint="Start here to see what a prediction rests on" pending={isPending} error={error} onRetry={() => void refetch()} empty={rows.length === 0 ? "No call is open now." : null}>
      <Suggestions type="prediction" onPick={onPick} rows={rows.map((call) => ({ id: call.id, label: call.claim, note: `${Math.round(call.confidence * 100)}% likely` }))} />
    </Suggested>
  );
}

function Suggested({ title, hint, pending, error, onRetry, empty, children }: { title: string; hint: string; pending: boolean; error: Error | null; onRetry: () => void; empty: string | null; children: ReactNode }) {
  return (
    <Panel title={title} hint={hint} flush>
      {pending ? (
        <div className="p-pad">
          <SkeletonRows rows={5} label={`Loading: ${title.toLowerCase()}`} />
        </div>
      ) : error ? (
        <div className="p-pad">
          <ErrorState compact explanation={explainError(error, title)} onRetry={onRetry} />
        </div>
      ) : empty ? (
        <p className="m-0 p-pad text-data text-muted">{empty}</p>
      ) : (
        children
      )}
    </Panel>
  );
}

/** Before a start is chosen: search for anything, or take one of the suggestions. There is no
 * view of the whole graph, because thousands of links read as noise. */
export function StartPage({ onPick }: StartPageProps) {
  const { sections } = useMe();
  return (
    <div className="grid min-w-0 animate-rise-in items-start gap-gap lg:grid-cols-2">
      <Panel title="Pick one thing to start from" hint="The graph then shows what it is linked to, a step or two out" className="lg:col-span-2">
        <div className="grid gap-x-10 gap-y-5 lg:grid-cols-2">
          <StartPicker onPick={onPick} />
          <dl className="m-0 grid gap-x-6 gap-y-2.5 text-data sm:grid-cols-2">
            {NODE_TYPES.map((type) => (
              <div key={type} className="flex items-start gap-2.5">
                <TypeGlyph type={type} className="mt-0.5 text-muted" />
                <div className="min-w-0">
                  <dt className="font-semibold">{TYPE_LABEL[type]}</dt>
                  <dd className="m-0 text-muted">{TYPE_MEANS[type]}</dd>
                </div>
              </div>
            ))}
          </dl>
        </div>
      </Panel>
      {sections.includes("themes") && <Themes onPick={onPick} />}
      {sections.includes("calls") && <Calls onPick={onPick} />}
    </div>
  );
}
