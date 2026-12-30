// Number, money and time formatting. Local browser time, native currency (plan §2, §7.3).

const moneyFormats = new Map<string, Intl.NumberFormat>();

/**
 * Each currency is grouped the way it is written, whatever the browser's locale: dollars in
 * thousands (en-US), rupees in lakh and crore (en-IN). The same book must read the same on
 * every device. Other currencies use en-US grouping.
 */
const CURRENCY_LOCALE: Record<string, string> = { USD: "en-US", INR: "en-IN" };
const localeOf = (currency: string) => CURRENCY_LOCALE[currency] ?? "en-US";

function moneyFormat(currency: string, digits: number): Intl.NumberFormat {
  const key = `${currency}:${digits}`;
  let format = moneyFormats.get(key);
  if (!format) {
    try {
      format = new Intl.NumberFormat(localeOf(currency), {
        style: "currency",
        currency,
        minimumFractionDigits: digits,
        maximumFractionDigits: digits,
      });
    } catch {
      // not an ISO currency code (a crypto unit, say): show the number and name the unit
      format = new Intl.NumberFormat("en-US", { maximumFractionDigits: Math.max(digits, 2) });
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

/** "core_index" -> "core index": identifiers shown as words where space allows. */
export function humanize(key: string): string {
  return key.replace(/[_.]+/g, " ");
}

const dateOnly = new Intl.DateTimeFormat(undefined, { day: "numeric", month: "short", year: "numeric" });
const shortStamp = new Intl.DateTimeFormat(undefined, { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" });
const shortStamp24 = new Intl.DateTimeFormat(undefined, { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit", hourCycle: "h23" });

/** The viewer's day and time on a 24-hour clock, to sit beside an exchange time. */
export function formatShortStamp24(iso: string): string {
  return shortStamp24.format(new Date(iso));
}

/** Local date, "20 Dec 2026". */
export function formatDate(iso: string): string {
  return dateOnly.format(new Date(iso));
}

/** Local day and time without the year, "25 Nov, 09:15". */
export function formatShortStamp(iso: string): string {
  return shortStamp.format(new Date(iso));
}

/** Short names for the exchange zones the API sends; any other zone is named in full. */
const ZONE_NAME: Record<string, string> = { "Asia/Kolkata": "IST", "America/New_York": "ET", "America/Chicago": "CT", UTC: "UTC" };
const zoneFormats = new Map<string, Intl.DateTimeFormat>();

function zoneFormat(zone: string): Intl.DateTimeFormat | null {
  let format = zoneFormats.get(zone);
  if (!format) {
    try {
      format = new Intl.DateTimeFormat(undefined, { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit", hourCycle: "h23", timeZone: zone });
    } catch {
      return null; // not a zone this browser knows
    }
    zoneFormats.set(zone, format);
  }
  return format;
}

/**
 * "25 Nov, 09:15 IST": the moment on the exchange's own clock, 24-hour (plan §7.3). The zone
 * is the row's `exchange_tz` from the API. Without one (FX, crypto, an unknown market) the
 * time is shown in UTC and labelled UTC; no zone is ever guessed here.
 */
export function formatExchangeTime(iso: string, exchangeTz: string | null | undefined): string {
  const format = exchangeTz ? zoneFormat(exchangeTz) : null;
  if (!exchangeTz || !format) return `${zoneFormat("UTC")!.format(new Date(iso))} UTC`;
  return `${format.format(new Date(iso))} ${ZONE_NAME[exchangeTz] ?? exchangeTz}`;
}

const quantity = new Intl.NumberFormat(undefined, { maximumFractionDigits: 6 });

/** A quantity as stored (a decimal string), without trailing zeros. */
export function formatQuantity(value: string): string {
  const number = Number(value);
  return Number.isFinite(number) ? quantity.format(number) : value;
}

/** A per-unit price: two decimals, more for small prices so a sub-rupee move is visible, and
 * for a coin worth a fraction of a cent as many as show four figures (at most eight). */
export function formatPrice(amount: number, currency: string): string {
  const size = Math.abs(amount);
  const places = size > 0 && size < 0.01 ? Math.min(8, 3 - Math.floor(Math.log10(size))) : size < 10 ? 4 : 2;
  return formatAmount(amount, currency, places);
}

/** "in 3h 05m" or "2d 4h ago", from a moment and the current time. */
export function formatRelative(iso: string, now: number): string {
  const delta = new Date(iso).getTime() - now;
  if (Math.abs(delta) < 1000) return "now";
  return delta > 0 ? `in ${formatSpan(delta)}` : `${formatSpan(-delta)} ago`;
}

const symbols = new Map<string, string>();

/** "₹" for INR, "$" for USD; the code itself when the locale has no symbol for it. */
export function currencySymbol(currency: string): string {
  let symbol = symbols.get(currency);
  if (symbol === undefined) {
    try {
      const parts = new Intl.NumberFormat(localeOf(currency), { style: "currency", currency, currencyDisplay: "narrowSymbol" }).formatToParts(0);
      symbol = parts.find((part) => part.type === "currency")?.value ?? currency;
    } catch {
      symbol = currency;
    }
    symbols.set(currency, symbol);
  }
  return symbol;
}

const dayFormats = new Map<string, Intl.DateTimeFormat>();

/** The calendar day ("2026-12-18") a moment falls on at the exchange (UTC without a zone): a
 * daily bar stamped at local midnight and a fill later that session share it. */
export function exchangeDay(iso: string, exchangeTz: string | null | undefined): string {
  const zone = exchangeTz ?? "UTC";
  let format = dayFormats.get(zone);
  if (!format) {
    try {
      format = new Intl.DateTimeFormat("en-CA", { year: "numeric", month: "2-digit", day: "2-digit", timeZone: zone });
    } catch {
      format = new Intl.DateTimeFormat("en-CA", { year: "numeric", month: "2-digit", day: "2-digit", timeZone: "UTC" });
    }
    dayFormats.set(zone, format);
  }
  return format.format(new Date(iso));
}
