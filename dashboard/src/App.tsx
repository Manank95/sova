import { useEffect, useState } from "react";
import { fetchHealth, fetchSummary, type Health, type Summary } from "./api";

function StatTile({ label, value }: { label: string; value: string | number }) {
  return (
    <div className="rounded-lg border border-zinc-800 bg-zinc-900/60 p-4">
      <div className="text-xs uppercase tracking-widest text-zinc-500">{label}</div>
      <div className="mt-1 font-mono text-2xl text-zinc-100">{value}</div>
    </div>
  );
}

function Placeholder({ title, phase }: { title: string; phase: string }) {
  return (
    <div className="flex min-h-40 flex-col items-start justify-between rounded-lg border border-dashed border-zinc-800 bg-zinc-950 p-4">
      <div className="text-sm font-medium text-zinc-300">{title}</div>
      <div className="text-xs text-zinc-600">arrives in {phase}</div>
    </div>
  );
}

export default function App() {
  const [health, setHealth] = useState<Health | null>(null);
  const [summary, setSummary] = useState<Summary | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    fetchHealth().then(setHealth).catch((e) => setError(String(e)));
    fetchSummary().then(setSummary).catch(() => undefined);
    const timer = setInterval(() => {
      fetchHealth().then(setHealth).catch(() => undefined);
      fetchSummary().then(setSummary).catch(() => undefined);
    }, 15000);
    return () => clearInterval(timer);
  }, []);

  const dbUp = health?.database === "up";

  return (
    <div className="min-h-screen bg-zinc-950 text-zinc-100">
      <header className="flex items-center justify-between border-b border-zinc-800 px-6 py-3">
        <div className="flex items-baseline gap-3">
          <h1 className="font-mono text-lg font-semibold tracking-tight">fin-claude</h1>
          <span className="text-xs text-zinc-500">operating picture</span>
        </div>
        <div className="flex items-center gap-2">
          <span className="rounded-full border border-amber-500/40 bg-amber-500/10 px-3 py-1 font-mono text-xs text-amber-400">
            PAPER MODE
          </span>
          <span
            className={`rounded-full px-3 py-1 font-mono text-xs ${
              dbUp
                ? "border border-emerald-500/40 bg-emerald-500/10 text-emerald-400"
                : "border border-red-500/40 bg-red-500/10 text-red-400"
            }`}
          >
            {dbUp ? "DB UP" : "DB DOWN"}
          </span>
        </div>
      </header>

      <main className="mx-auto max-w-6xl space-y-6 p-6">
        {error && !health && (
          <div className="rounded-lg border border-red-500/40 bg-red-500/10 p-3 font-mono text-xs text-red-300">
            API unreachable: {error} — start it with `make api`
          </div>
        )}

        <section className="grid grid-cols-2 gap-4 md:grid-cols-4">
          <StatTile label="Events" value={summary?.events ?? "—"} />
          <StatTile label="Open predictions" value={summary?.predictions_open ?? "—"} />
          <StatTile label="Predictions total" value={summary?.predictions_total ?? "—"} />
          <StatTile label="Strategies" value={summary?.strategies ?? "—"} />
        </section>

        <section className="grid grid-cols-1 gap-4 md:grid-cols-2 lg:grid-cols-3">
          <Placeholder title="Live event stream + annotations" phase="Phase 5" />
          <Placeholder title="Prediction ledger + calibration" phase="Phase 2/5" />
          <Placeholder title="Event-link graph explorer" phase="Phase 5" />
          <Placeholder title="World map — OSINT signals & money flow" phase="Phase 5" />
          <Placeholder title="Portfolio & allocations" phase="Phase 3/5" />
          <Placeholder title="Orchestrator chat" phase="Phase 5" />
        </section>
      </main>
    </div>
  );
}
