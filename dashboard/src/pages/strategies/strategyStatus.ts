import type { DotShape, Tone } from "../../ui";

interface StatusLook {
  tone: Tone;
  shape: DotShape;
  label: string;
}

const LOOKS: Record<string, StatusLook> = {
  paper: { tone: "gain", shape: "on", label: "Paper trading" },
  backtest: { tone: "neutral", shape: "idle", label: "Backtest only, not trading" },
  paused: { tone: "signal", shape: "partial", label: "Paused" },
  halted: { tone: "fault", shape: "alert", label: "Halted" },
};

/** How a strategy status reads as a dot: colour, shape and words agree. */
export function statusLook(status: string): StatusLook {
  return LOOKS[status] ?? { tone: "neutral", shape: "partial", label: status };
}
