// Number, money and time formatting. Local browser time, native currency (plan §2, §7.3).

const moneyFormats = new Map<string, Intl.NumberFormat>();

function moneyFormat(currency: string, digits: number): Intl.NumberFormat {
  const key = `${currency}:${digits}`;
  let format = moneyFormats.get(key);
  if (!format) {
    try {
      format = new Intl.NumberFormat(undefined, {
        style: "currency",
        currency,
        minimumFractionDigits: digits,
        maximumFractionDigits: digits,
      });
    } catch {
      // not an ISO currency code (a crypto unit, say): show the number and name the unit
      format = new Intl.NumberFormat(undefined, { maximumFractionDigits: Math.max(digits, 2) });
    }
    moneyFormats.set(key, format);
  }
  return format;
}

export type Direction = "up" | "down" | "flat";

export function direction(value: number): Direction {
  if (value > 0) return "up";
  if (value < 0) return "down";
  return "flat";
}

/** "▲ +" / "▼ −" / "": the arrow and the sign travel together so colour is never the only cue. */
export function signPrefix(dir: Direction): string {
  if (dir === "up") return "▲ +";
  if (dir === "down") return "▼ \u2212";
  return "";
}

/** Formats the absolute amount in its currency; whole units by default above 1,000. */
export function formatAmount(amount: number, currency: string, digits?: number): string {
  const places = digits ?? (Math.abs(amount) >= 1000 ? 0 : 2);
  const format = moneyFormat(currency, places);
  const text = format.format(Math.abs(amount));
  return format.resolvedOptions().style === "currency" ? text : `${text} ${currency}`;
}

const pctFormats = new Map<number, Intl.NumberFormat>();

/** `value` is in percent units: 0.31 means 0.31%. */
export function formatPct(value: number, digits = 2): string {
  let format = pctFormats.get(digits);
  if (!format) {
    format = new Intl.NumberFormat(undefined, {
      minimumFractionDigits: digits,
      maximumFractionDigits: digits,
    });
    pctFormats.set(digits, format);
  }
  return `${format.format(Math.abs(value))}%`;
}

const clock = new Intl.DateTimeFormat(undefined, { hour: "2-digit", minute: "2-digit" });
const dayClock = new Intl.DateTimeFormat(undefined, {
  weekday: "short",
  hour: "2-digit",
  minute: "2-digit",
});
const fullStamp = new Intl.DateTimeFormat(undefined, {
  dateStyle: "medium",
  timeStyle: "short",
});

/** Local wall-clock time, "14:35". */
export function formatClock(iso: string): string {
  return clock.format(new Date(iso));
}

/** Local weekday and time, "Mon 09:30". */
export function formatDayClock(iso: string): string {
  return dayClock.format(new Date(iso));
}

/** Local date and time for tooltips, "20 Dec 2026, 14:35". */
export function formatStamp(iso: string): string {
  return fullStamp.format(new Date(iso));
}

/** "6h 12m", "12m 05s", "42s". Negative spans read as "now". */
export function formatSpan(ms: number): string {
  if (ms <= 0) return "now";
  const total = Math.floor(ms / 1000);
  const days = Math.floor(total / 86_400);
  const hours = Math.floor((total % 86_400) / 3600);
  const minutes = Math.floor((total % 3600) / 60);
  const seconds = total % 60;
  if (days > 0) return `${days}d ${hours}h`;
  if (hours > 0) return `${hours}h ${String(minutes).padStart(2, "0")}m`;
  if (minutes > 0) return `${minutes}m ${String(seconds).padStart(2, "0")}s`;
  return `${seconds}s`;
}

export function humanize(key: string): string {
  return key.replace(/[_.]+/g, " ");
}
