/**
 * Chart data adapters: turn analytics rows into what the Insights charts draw. Pure (no React,
 * no SVG), so the edge cases are unit-tested: zero-filled months, the "not recorded" and
 * "no account" buckets, negative net spending, and a savings rate that doesn't exist yet.
 */
import { formatBps } from "./money";

const SHORT_MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];

/** "2026-08" -> "Aug" */
export function shortMonth(month: string): string {
  return SHORT_MONTHS[Number(month.slice(5, 7)) - 1] ?? month;
}

/** A savings rate for display. null (no income that month) shows as "—", never "0%". */
export function rateLabel(bps: number | null | undefined): string {
  return bps === null || bps === undefined ? "—" : formatBps(bps);
}

const METHOD_LABEL: Record<string, string> = { UPI: "UPI", CARD: "Card", CASH: "Cash", UNKNOWN: "Not recorded" };

/** Payment method for display; imported rows without one are "Not recorded". */
export function methodLabel(method: string): string {
  return METHOD_LABEL[method] ?? method;
}

// ---- donut ---------------------------------------------------------------------------------

export interface DonutInput {
  key: string;
  label: string;
  amountPaise: number;
  color: string | null;
}

export interface DonutSlice extends DonutInput {
  /** Share of the slices' total, 0..1. */
  fraction: number;
  /** Angles in radians, clockwise from 12 o'clock. */
  start: number;
  end: number;
}

export const OTHER_KEY = "other";

/**
 * Slices for positive spending, largest first. Beyond `max` slices the rest merge into "Other"
 * so small categories stay readable. Net-negative categories (refunds only) aren't drawn:
 * a slice can't be smaller than nothing.
 */
export function donutSlices(items: readonly DonutInput[], max = 5, otherColor: string | null = null): DonutSlice[] {
  const positive = items.filter((i) => i.amountPaise > 0).sort((a, b) => b.amountPaise - a.amountPaise);
  const shown = positive.length > max ? positive.slice(0, max - 1) : positive;
  const rest = positive.slice(shown.length);
  const merged: DonutInput[] = rest.length
    ? [...shown, { key: OTHER_KEY, label: "Other", amountPaise: rest.reduce((s, r) => s + r.amountPaise, 0), color: otherColor }]
    : shown;
  const total = merged.reduce((s, i) => s + i.amountPaise, 0);
  let angle = 0;
  return merged.map((i) => {
    const fraction = total ? i.amountPaise / total : 0;
    const slice = { ...i, fraction, start: angle, end: angle + fraction * Math.PI * 2 };
    angle = slice.end;
    return slice;
  });
}

/** SVG path for a ring segment (outer radius r, thickness w), centred in a size x size box. */
export function arcPath(size: number, r: number, w: number, start: number, end: number): string {
  const c = size / 2;
  // A full circle can't be one arc; stop a hair short so a single slice still draws.
  const sweep = Math.min(end - start, Math.PI * 2 - 1e-4);
  const e = start + sweep;
  const large = sweep > Math.PI ? 1 : 0;
  const point = (radius: number, a: number) => `${(c + radius * Math.sin(a)).toFixed(2)} ${(c - radius * Math.cos(a)).toFixed(2)}`;
  const inner = r - w;
  return [
    `M ${point(r, start)}`,
    `A ${r} ${r} 0 ${large} 1 ${point(r, e)}`,
    `L ${point(inner, e)}`,
    `A ${inner} ${inner} 0 ${large} 0 ${point(inner, start)}`,
    "Z",
  ].join(" ");
}

// ---- bars and the trend line -----------------------------------------------------------------

export interface MonthTotals {
  month: string;
  income_paise: number;
  expenses_paise: number;
  savings_paise: number;
  savings_rate_bps: number | null;
}

export interface BarPair {
  month: string;
  label: string;
  income: number;
  expenses: number;
  /** Heights 0..1 against the largest bar on the chart; negative spending draws as 0. */
  incomeRatio: number;
  expensesRatio: number;
}

export function incomeExpenseBars(points: readonly MonthTotals[]): BarPair[] {
  const top = Math.max(0, ...points.flatMap((p) => [p.income_paise, p.expenses_paise]));
  const ratio = (v: number) => (top > 0 ? Math.max(0, v) / top : 0);
  return points.map((p) => ({
    month: p.month,
    label: shortMonth(p.month),
    income: p.income_paise,
    expenses: p.expenses_paise,
    incomeRatio: ratio(p.income_paise),
    expensesRatio: ratio(p.expenses_paise),
  }));
}

export interface LinePoint {
  month: string;
  value: number;
  x: number;
  y: number;
}

/**
 * Points for a line of `values` (one per month, zero-filled) in a width x height box with
 * `pad` inside the edges. The scale includes 0, so a negative month dips below the baseline
 * and an all-zero year is a flat line on it. `baseline` is the y of zero.
 */
export function linePoints(
  points: readonly { month: string; value: number }[],
  width: number,
  height: number,
  pad = 8,
): { points: LinePoint[]; baseline: number; path: string } {
  const values = points.map((p) => p.value);
  const max = Math.max(0, ...values);
  const min = Math.min(0, ...values);
  const span = max - min || 1;
  const step = points.length > 1 ? (width - pad * 2) / (points.length - 1) : 0;
  const y = (v: number) => pad + (height - pad * 2) * (1 - (v - min) / span);
  const out = points.map((p, i) => ({ month: p.month, value: p.value, x: pad + step * i, y: y(p.value) }));
  const path = out.map((p, i) => `${i ? "L" : "M"} ${p.x.toFixed(2)} ${p.y.toFixed(2)}`).join(" ");
  return { points: out, baseline: y(0), path };
}

// ---- month-over-month ------------------------------------------------------------------------

export interface ChangeLike {
  current_paise: number;
  previous_paise: number;
  delta_paise: number;
  pct_bps: number | null;
}

export type DeltaTone = "good" | "bad" | "flat";

/**
 * "12% more than July". `higherIsGood` is false for spending, true for income and savings.
 * With nothing last month there is no percentage to give.
 */
export function deltaLabel(c: ChangeLike, previousMonthName: string, higherIsGood: boolean): { text: string; tone: DeltaTone } {
  if (c.delta_paise === 0) return { text: `Same as ${previousMonthName}`, tone: "flat" };
  if (c.pct_bps === null) return { text: `Nothing in ${previousMonthName}`, tone: "flat" };
  const up = c.delta_paise > 0;
  return {
    text: `${formatBps(Math.abs(c.pct_bps))} ${up ? "more" : "less"} than ${previousMonthName}`,
    tone: up === higherIsGood ? "good" : "bad",
  };
}
