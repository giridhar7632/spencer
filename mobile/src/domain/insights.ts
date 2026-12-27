/**
 * Monthly report insights: deterministic rules with templated wording (plan section 16).
 * A line-by-line port of backend/app/modules/reports/insights.py; both run the shared fixtures
 * in shared/fixtures/insights, so the report reads the same offline as it does from the server.
 */
import { type MonthFigures, ratioBps, summarize } from "./analytics";
import { formatBps, formatInr } from "./money";

// A category change is worth mentioning only when it is both relatively and absolutely large.
const CATEGORY_CHANGE_MIN_BPS = 3_000; // 30%
const CATEGORY_CHANGE_MIN_PAISE = 100_000; // ₹1,000
const MAX_CATEGORY_INSIGHTS = 3;
const SAVINGS_RATE_MIN_CHANGE_BPS = 500; // 5 percentage points
const CARD_CHANGE_MIN_BPS = 2_000; // 20%
const CARD_CHANGE_MIN_PAISE = 100_000;

export type Tone = "positive" | "neutral" | "attention";

export interface Insight {
  code: string;
  tone: Tone;
  text: string;
}

export interface CategoryAmount {
  /** Category id, or "" for uncategorised. */
  key: string;
  name: string;
  amount_paise: number;
}

export interface InsightInputs {
  month_name: string;
  figures: MonthFigures;
  previous: MonthFigures;
  has_previous: boolean;
  /** Largest first. */
  categories: CategoryAmount[];
  previous_categories: CategoryAmount[];
  cash_withdrawn_paise: number;
  cash_spent_paise: number;
  card_spending_paise: number;
  previous_card_spending_paise: number;
  days_counted: number;
  days_without_spending: number;
}

/** Relative to the size of the previous value, so the sign always follows `delta`. */
export function change(current: number, previous: number): { delta: number; pctBps: number | null } {
  const delta = current - previous;
  return { delta, pctBps: ratioBps(delta, Math.abs(previous)) };
}

export function buildInsights(i: InsightInputs): Insight[] {
  return [...topCategories(i), ...categoryChanges(i), ...savingsRate(i), ...cash(i), ...cards(i), ...noSpendDays(i)];
}

function topCategories(i: InsightInputs): Insight[] {
  const top = i.categories.filter((c) => c.amount_paise > 0).slice(0, 3);
  if (!top.length) return [];
  const parts = top.map((c) => `${c.name} ${formatInr(c.amount_paise)}`).join(", ");
  return [{ code: "TOP_CATEGORIES", tone: "neutral", text: `Most of your spending went to ${parts}.` }];
}

function categoryChanges(i: InsightInputs): Insight[] {
  if (!i.has_previous) return [];
  const now = new Map(i.categories.map((c) => [c.key, c]));
  const before = new Map(i.previous_categories.map((c) => [c.key, c]));
  const keys = new Set([...now.keys(), ...before.keys()]);
  const candidates: { size: number; name: string; delta: number; pct: number; previous: number; current: number }[] = [];
  for (const key of keys) {
    const cur = now.get(key);
    const prev = before.get(key);
    const current = cur?.amount_paise ?? 0;
    const previous = prev?.amount_paise ?? 0;
    const c = change(current, previous);
    if (previous <= 0 || c.pctBps === null) continue; // new categories are covered by "top categories"
    if (Math.abs(c.delta) >= CATEGORY_CHANGE_MIN_PAISE && Math.abs(c.pctBps) >= CATEGORY_CHANGE_MIN_BPS) {
      candidates.push({ size: Math.abs(c.delta), name: (cur ?? prev)!.name, delta: c.delta, pct: c.pctBps, previous, current });
    }
  }
  // Python sorts by (-size, name.lower()); compare code points like Python does.
  candidates.sort((a, b) => b.size - a.size || (a.name.toLowerCase() < b.name.toLowerCase() ? -1 : a.name.toLowerCase() > b.name.toLowerCase() ? 1 : 0));
  return candidates.slice(0, MAX_CATEGORY_INSIGHTS).map((c) =>
    c.delta > 0
      ? { code: "CATEGORY_UP", tone: "attention", text: `${c.name} rose ${formatBps(c.pct)} to ${formatInr(c.current)} (from ${formatInr(c.previous)}).` }
      : { code: "CATEGORY_DOWN", tone: "positive", text: `${c.name} fell ${formatBps(-c.pct)} to ${formatInr(c.current)} (from ${formatInr(c.previous)}).` },
  );
}

function savingsRate(i: InsightInputs): Insight[] {
  const rate = summarize(i.figures).savings_rate_bps;
  if (rate === null) return [];
  const previous = i.has_previous ? summarize(i.previous).savings_rate_bps : null;
  if (previous !== null && Math.abs(rate - previous) >= SAVINGS_RATE_MIN_CHANGE_BPS) {
    const up = rate > previous;
    return [
      {
        code: "SAVINGS_RATE_CHANGE",
        tone: up ? "positive" : "attention",
        text: `You saved ${formatBps(rate)} of your income, ${up ? "up" : "down"} from ${formatBps(previous)} last month.`,
      },
    ];
  }
  return [{ code: "SAVINGS_RATE", tone: rate > 0 ? "positive" : "attention", text: `You saved ${formatBps(rate)} of your income.` }];
}

function cash(i: InsightInputs): Insight[] {
  if (i.cash_withdrawn_paise === 0 && i.cash_spent_paise === 0) return [];
  return [
    {
      code: "CASH_FLOW",
      tone: "neutral",
      text: `You withdrew ${formatInr(i.cash_withdrawn_paise)} in cash and recorded ${formatInr(i.cash_spent_paise)} of cash spending.`,
    },
  ];
}

function cards(i: InsightInputs): Insight[] {
  if (i.card_spending_paise === 0) return [];
  const c = change(i.card_spending_paise, i.previous_card_spending_paise);
  const large =
    i.has_previous &&
    i.previous_card_spending_paise > 0 &&
    c.pctBps !== null &&
    Math.abs(c.delta) >= CARD_CHANGE_MIN_PAISE &&
    Math.abs(c.pctBps) >= CARD_CHANGE_MIN_BPS;
  if (large && c.pctBps !== null) {
    const more = c.delta > 0;
    return [
      {
        code: "CARD_SPENDING_CHANGE",
        tone: more ? "attention" : "positive",
        text: `Card spending was ${formatInr(i.card_spending_paise)}, ${formatBps(Math.abs(c.pctBps))} ${more ? "more" : "less"} than last month.`,
      },
    ];
  }
  return [{ code: "CARD_SPENDING", tone: "neutral", text: `Card spending was ${formatInr(i.card_spending_paise)}.` }];
}

function noSpendDays(i: InsightInputs): Insight[] {
  if (i.days_counted === 0 || i.days_without_spending === 0) return [];
  const days = i.days_without_spending;
  return [{ code: "NO_SPEND_DAYS", tone: "positive", text: `${days} ${days === 1 ? "day" : "days"} in ${i.month_name} without any spending.` }];
}
