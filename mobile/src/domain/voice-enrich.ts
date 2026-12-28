/**
 * Checks on the language model's answer, for direct Supabase mode (no Python server). Started as
 * a port of backend/app/modules/voice/enrich.py; direct mode adds investments, series ("every
 * day from 1 to 25 Dec except the 20th") and dates up to a year back for filling in old months.
 * The model's output is never trusted. Pure: no database, so it is tested directly.
 *
 * The LLM function only relays the model's raw answer. Here every proposal is re-checked:
 * amount range and exact paise, category against your own list, a one-year date window, payment
 * method and account, a duplicate hint, and the expense a refund belongs to.
 */
import type { Proposal, VoiceFlagName } from "@/sync/api";
import { addDays, monthOf, monthRange, weekdayOf } from "./dates";

export const MAX_AMOUNT_PAISE = 100_000_000; // ₹10,00,000
/** How far back a spoken date may go (backfilling old months). Older dates become today. */
export const DATE_WINDOW_DAYS = 366;
/** Past this, a card says how long ago its date is, so a wrong year is easy to spot. */
export const OLD_AFTER_DAYS = 60;
export const DUPLICATE_WINDOW_DAYS = 2;
/** Cards one note can produce. More than this and the rest are named as left out, not dropped silently. */
export const MAX_PROPOSALS = 50;
const METHODS = ["UPI", "CARD", "CASH"] as const;
type Method = (typeof METHODS)[number];
type TxnType = "EXPENSE" | "INCOME" | "REFUND" | "INVESTMENT";

/** "Every day from 1 to 25 Dec except 20 and 21". The phone turns it into dates; the model never lists them. */
export interface Repeat {
  frequency: "DAILY" | "WEEKLY" | "MONTHLY";
  from: string;
  to: string;
  /** WEEKLY: 0 = Sunday ... 6 = Saturday. null = the weekday of `from`. */
  weekdays: number[] | null;
  /** MONTHLY: 1 to 31 (a short month uses its last day). null = the day of `from`. */
  day_of_month: number | null;
  except_dates: string[];
}

/** One transaction as the model returns it (the VoiceExtraction schema). */
export interface ProposedTxn {
  type: TxnType;
  /** Rupees as spoken, exactly as the model wrote it ("450", "2500.00", 1.5). */
  amount: string;
  description: string;
  category: string | null;
  payment_method: Method | null;
  occurred_on: string;
  confidence: number;
  repeat: Repeat | null;
}

export interface VoiceExtraction {
  transactions: ProposedTxn[];
  unparsed_fragments: string[];
}

export interface CategoryRef {
  id: string;
  name: string;
}

export interface RecentTxn {
  id: string;
  type: string;
  amountPaise: number;
  description: string;
  occurredOn: string;
  categoryId: string | null;
}

export interface EnrichContext {
  today: string;
  /** Active expense categories. */
  categories: readonly CategoryRef[];
  /** Active investment categories (the first is the default for an investment). */
  investmentCategories?: readonly CategoryRef[];
  /** Payment method -> account. */
  defaults: Partial<Record<Method, string>>;
  lastMethod: string | null;
  /** Newest first, the last year. */
  recent: readonly RecentTxn[];
}

// ---- schema check (what Pydantic did on the server) -----------------------------------------

const AMOUNT = /^\d{1,10}(\.\d{1,2})?$/; // at most 12 digits, 2 of them after the point
const DAY = /^\d{4}-\d{2}-\d{2}$/;

function validDay(value: string): boolean {
  if (!DAY.test(value)) return false;
  const [y, m, d] = value.split("-").map(Number) as [number, number, number];
  const date = new Date(Date.UTC(y, m - 1, d));
  return date.getUTCFullYear() === y && date.getUTCMonth() === m - 1 && date.getUTCDate() === d;
}

/** The model's answer if it matches the schema, else null (the caller reports bad output). */
export function parseExtraction(raw: unknown): VoiceExtraction | null {
  if (!raw || typeof raw !== "object") return null;
  const { transactions, unparsed_fragments } = raw as Record<string, unknown>;
  if (!Array.isArray(transactions)) return null;
  if (!Array.isArray(unparsed_fragments) || !unparsed_fragments.every((f) => typeof f === "string")) return null;
  const out: ProposedTxn[] = [];
  for (const t of transactions) {
    if (!t || typeof t !== "object") return null;
    const x = t as Record<string, unknown>;
    if (x.type !== "EXPENSE" && x.type !== "INCOME" && x.type !== "REFUND" && x.type !== "INVESTMENT") return null;
    const amount = typeof x.amount === "number" ? String(x.amount) : x.amount;
    if (typeof amount !== "string" || !AMOUNT.test(amount) || Number(amount) <= 0) return null;
    if (typeof x.description !== "string" || x.description.length > 80) return null;
    if (x.category !== null && typeof x.category !== "string") return null;
    if (x.payment_method !== null && !METHODS.includes(x.payment_method as Method)) return null;
    if (typeof x.occurred_on !== "string" || !validDay(x.occurred_on)) return null;
    if (typeof x.confidence !== "number" || x.confidence < 0 || x.confidence > 1) return null;
    const repeat = x.repeat === undefined || x.repeat === null ? null : parseRepeat(x.repeat);
    if (repeat === undefined) return null;
    out.push({
      type: x.type,
      amount,
      description: x.description,
      category: x.category as string | null,
      payment_method: x.payment_method as Method | null,
      occurred_on: x.occurred_on,
      confidence: x.confidence,
      repeat,
    });
  }
  return { transactions: out, unparsed_fragments: unparsed_fragments as string[] };
}

/** A valid repeat, or undefined when it doesn't match the schema. */
function parseRepeat(raw: unknown): Repeat | undefined {
  if (!raw || typeof raw !== "object") return undefined;
  const r = raw as Record<string, unknown>;
  if (r.frequency !== "DAILY" && r.frequency !== "WEEKLY" && r.frequency !== "MONTHLY") return undefined;
  if (typeof r.from !== "string" || !validDay(r.from) || typeof r.to !== "string" || !validDay(r.to)) return undefined;
  const weekdays = r.weekdays ?? null;
  if (weekdays !== null && (!Array.isArray(weekdays) || !weekdays.every((d) => Number.isInteger(d) && d >= 0 && d <= 6))) return undefined;
  const dom = r.day_of_month ?? null;
  if (dom !== null && (!Number.isInteger(dom) || (dom as number) < 1 || (dom as number) > 31)) return undefined;
  const except = r.except_dates ?? [];
  if (!Array.isArray(except) || except.length > 366 || !except.every((d) => typeof d === "string" && validDay(d))) return undefined;
  return {
    frequency: r.frequency,
    from: r.from,
    to: r.to,
    weekdays: weekdays as number[] | null,
    day_of_month: dom as number | null,
    except_dates: except as string[],
  };
}

// ---- series --------------------------------------------------------------------------------

const SHORT_MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
const WEEKDAY_NAMES = ["Sunday", "Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday"];

/** "2026-12-05" -> "5 Dec" */
export function shortDay(day: string): string {
  return `${Number(day.slice(8, 10))} ${SHORT_MONTHS[Number(day.slice(5, 7)) - 1]}`;
}

const ordinal = (n: number) => `${n}${n % 10 === 1 && n !== 11 ? "st" : n % 10 === 2 && n !== 12 ? "nd" : n % 10 === 3 && n !== 13 ? "rd" : "th"}`;

/**
 * Every date a repeat covers, oldest first: from `from` to `to` (both included), never after
 * today and never more than a year back, minus the except dates. Empty when nothing is left.
 */
export function expandRepeat(repeat: Repeat, today: string): string[] {
  const earliest = addDays(today, -DATE_WINDOW_DAYS);
  const start = repeat.from < earliest ? earliest : repeat.from;
  const end = repeat.to > today ? today : repeat.to;
  if (start > end) return [];
  const except = new Set(repeat.except_dates);
  const weekdays = new Set(repeat.weekdays ?? [weekdayOf(repeat.from)]);
  const dom = repeat.day_of_month ?? Number(repeat.from.slice(8, 10));
  const out: string[] = [];
  for (let d = start; d <= end; d = addDays(d, 1)) {
    if (except.has(d)) continue;
    if (repeat.frequency === "WEEKLY" && !weekdays.has(weekdayOf(d))) continue;
    if (repeat.frequency === "MONTHLY") {
      const last = Number(monthRange(monthOf(d)).end.slice(8, 10));
      if (Number(d.slice(8, 10)) !== Math.min(dom, last)) continue;
    }
    out.push(d);
  }
  return out;
}

/** "Every day · 1 Dec to 25 Dec, except 20 Dec, 21 Dec" */
export function repeatLabel(repeat: Repeat): string {
  const how =
    repeat.frequency === "DAILY"
      ? "Every day"
      : repeat.frequency === "WEEKLY"
        ? `Every ${(repeat.weekdays ?? [weekdayOf(repeat.from)]).map((d) => WEEKDAY_NAMES[d]).join(", ")}`
        : `On the ${ordinal(repeat.day_of_month ?? Number(repeat.from.slice(8, 10)))}`;
  const range = `${shortDay(repeat.from)} to ${shortDay(repeat.to)}`;
  const except = repeat.except_dates.length ? `, except ${repeat.except_dates.map(shortDay).join(", ")}` : "";
  return `${how} · ${range}${except}`;
}

// ---- helpers ------------------------------------------------------------------------------

/** Exact rupees -> paise, or null when out of range or finer than a paisa. */
export function toPaise(amount: string): number | null {
  const match = /^(\d+)(?:\.(\d{1,2}))?$/.exec(amount);
  if (!match) return null;
  const paise = Number(match[1]) * 100 + Number((match[2] ?? "").padEnd(2, "0"));
  return paise > 0 && paise <= MAX_AMOUNT_PAISE ? paise : null;
}

const words = (text: string) => text.toLowerCase().match(/[a-z0-9]+/g) ?? [];

/** Python's difflib.SequenceMatcher(None, a, b).ratio() (no junk heuristic for short strings). */
export function similarityRatio(a: string, b: string): number {
  if (!a.length && !b.length) return 1;
  const matches = (aLo: number, aHi: number, bLo: number, bHi: number): number => {
    // Longest common block: earliest in a, then earliest in b, like difflib.
    let best = 0;
    let bestI = aLo;
    let bestJ = bLo;
    let prev = new Array<number>(bHi - bLo + 1).fill(0);
    for (let i = aLo; i < aHi; i++) {
      const row = new Array<number>(bHi - bLo + 1).fill(0);
      for (let j = bLo; j < bHi; j++) {
        if (a[i] === b[j]) {
          const k = prev[j - bLo]! + 1;
          row[j - bLo + 1] = k;
          if (k > best) {
            best = k;
            bestI = i - k + 1;
            bestJ = j - k + 1;
          }
        }
      }
      prev = row;
    }
    if (!best) return 0;
    return best + matches(aLo, bestI, bLo, bestJ) + matches(bestI + best, aHi, bestJ + best, bHi);
  };
  return (2 * matches(0, a.length, 0, b.length)) / (a.length + b.length);
}

/** Same words, one set inside the other ("Lunch" vs "Lunch at office"), or close spelling. */
export function similar(a: string, b: string): boolean {
  const wa = words(a);
  const wb = words(b);
  if (!wa.length || !wb.length) return false;
  const sa = new Set(wa);
  const sb = new Set(wb);
  const subset = (x: Set<string>, y: Set<string>) => [...x].every((w) => y.has(w));
  if (subset(sa, sb) || subset(sb, sa)) return true;
  return similarityRatio(wa.join(" "), wb.join(" ")) >= 0.75;
}

export function defaultMethod(ctx: EnrichContext): Method {
  if (METHODS.includes(ctx.lastMethod as Method)) return ctx.lastMethod as Method;
  return METHODS.find((m) => ctx.defaults[m]) ?? "UPI";
}

const title = (type: TxnType) => type.charAt(0) + type.slice(1).toLowerCase();

function findCategory(name: string | null, ctx: EnrichContext): CategoryRef | undefined {
  if (!name) return undefined;
  const wanted = name.trim().toLowerCase();
  return ctx.categories.find((c) => c.name.toLowerCase() === wanted);
}

// ---- enrichment ---------------------------------------------------------------------------

type Flag = VoiceFlagName;

const matches = (r: RecentTxn, type: TxnType, paise: number, description: string) =>
  r.type === type && r.amountPaise === paise && similar(r.description, description);

function proposal(txn: ProposedTxn, paise: number, ctx: EnrichContext, dates: string[] | null, label: string | null): Proposal {
  const flags: Flag[] = [];
  let occurredOn = dates ? dates[0]! : txn.occurred_on;
  if (!dates && (occurredOn < addDays(ctx.today, -DATE_WINDOW_DAYS) || occurredOn > ctx.today)) {
    occurredOn = ctx.today;
    flags.push("date_adjusted");
  } else if (occurredOn < addDays(ctx.today, -OLD_AFTER_DAYS)) {
    flags.push("old_date");
  }

  let category: CategoryRef | undefined;
  let method: Method | null = null;
  let account: string | null = null;
  let refundOf: string | null = null;
  if (txn.type === "INCOME") {
    account = ctx.defaults.UPI ?? null; // salary and transfers land in the bank
  } else if (txn.type === "INVESTMENT") {
    // Paid from the bank behind UPI into the investments account (chosen when saving).
    const kinds = ctx.investmentCategories ?? [];
    const wanted = txn.category?.trim().toLowerCase();
    category = kinds.find((c) => c.name.toLowerCase() === wanted) ?? kinds[0];
    account = ctx.defaults.UPI ?? null;
  } else {
    category = findCategory(txn.category, ctx);
    method = txn.payment_method;
    if (method === null) {
      method = defaultMethod(ctx);
      flags.push("method_inferred");
    }
    account = ctx.defaults[method] ?? null;
  }

  if ((txn.type === "EXPENSE" || txn.type === "INVESTMENT") && !category) flags.push("needs_category");
  if (txn.type === "REFUND") {
    const original = ctx.recent.find(
      (r) => r.type === "EXPENSE" && r.amountPaise >= paise && r.occurredOn <= occurredOn && similar(r.description, txn.description),
    );
    if (!original) flags.push("needs_refund_target");
    else {
      refundOf = original.id;
      category ??= ctx.categories.find((c) => c.id === original.categoryId);
    }
  }

  // Duplicates: a series skips the exact days that already have a match; a single entry looks
  // two days either side of its date.
  let duplicate: RecentTxn | undefined;
  let skipped: string[] | null = null;
  if (dates) {
    const taken = new Set(ctx.recent.filter((r) => matches(r, txn.type, paise, txn.description)).map((r) => r.occurredOn));
    skipped = dates.filter((d) => taken.has(d));
    if (skipped.length) flags.push("possible_duplicate");
  } else {
    const from = addDays(occurredOn, -DUPLICATE_WINDOW_DAYS);
    const to = addDays(occurredOn, DUPLICATE_WINDOW_DAYS);
    duplicate = ctx.recent.find((r) => matches(r, txn.type, paise, txn.description) && r.occurredOn >= from && r.occurredOn <= to);
    if (duplicate) flags.push("possible_duplicate");
  }

  return {
    type: txn.type,
    amount_paise: paise,
    description: txn.description.trim() || (category ? category.name : title(txn.type)),
    category_id: category?.id ?? null,
    category_name: category?.name ?? null,
    payment_method: method,
    account_id: account,
    occurred_on: occurredOn,
    confidence: Math.round(txn.confidence * 100) / 100,
    refund_of_transaction_id: refundOf,
    duplicate_of: duplicate?.id ?? null,
    flags,
    dates,
    skipped_dates: skipped,
    repeat_label: label,
  };
}

/** Proposals the phone can show, plus the fragments it should mention but can't propose. */
export function enrich(extraction: VoiceExtraction, ctx: EnrichContext): { proposals: Proposal[]; unparsed: string[] } {
  const proposals: Proposal[] = [];
  const unparsed = extraction.unparsed_fragments.map((f) => f.trim()).filter(Boolean);
  const kept = extraction.transactions.slice(0, MAX_PROPOSALS);
  const left = extraction.transactions.length - kept.length;
  for (const txn of kept) {
    const paise = toPaise(txn.amount);
    if (paise === null) {
      unparsed.push(`${txn.description.trim() || title(txn.type)} ₹${txn.amount}`);
      continue;
    }
    if (txn.repeat) {
      // Refunds don't repeat: each one belongs to one earlier expense.
      const dates = txn.type === "REFUND" ? [] : expandRepeat(txn.repeat, ctx.today);
      if (!dates.length) {
        unparsed.push(`${txn.description.trim() || title(txn.type)}: no past dates left in that range`);
        continue;
      }
      proposals.push(proposal(txn, paise, ctx, dates, repeatLabel(txn.repeat)));
      continue;
    }
    proposals.push(proposal(txn, paise, ctx, null, null));
  }
  const notes = unparsed.slice(0, 10);
  if (left > 0) notes.push(`${left} more ${left === 1 ? "entry" : "entries"} in this note. Add them in another note.`);
  return { proposals, unparsed: notes };
}
