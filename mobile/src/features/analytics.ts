/**
 * Local analytics over SQLite, so the dashboard works offline. Each query mirrors
 * backend/app/modules/analytics/repository.py and service.py, and the golden fixtures in
 * shared/fixtures/analytics check that the phone and the server produce identical numbers.
 * Every query counts the same rows: POSTED, not deleted, in [start, end) on the local date.
 */
import { sql } from "drizzle-orm";
import type { components } from "@/api/schema";
import { addDays, addMonths, monthLabel, monthName, monthRange } from "@/domain/dates";
import { buildInsights, change, type CategoryAmount } from "@/domain/insights";
import {
  byAmountThenName,
  EMPTY_FIGURES,
  type MonthFigures,
  shareBps,
  summarize,
  type Summary,
  UNKNOWN_PAYMENT_METHOD,
} from "@/domain/analytics";
import type { AccountType } from "@/domain/inference";
import type { Store } from "@/repositories";

export const UNCATEGORISED = "Uncategorised";

/** [start, end) for a "YYYY-MM" month. */
function bounds(month: string): { start: string; end: string } {
  const { start, end } = monthRange(month);
  return { start, end: addDays(end, 1) };
}

const counted = (start: string, end: string) =>
  sql`t.deleted_at IS NULL AND t.status = 'POSTED' AND t.occurred_on >= ${start} AND t.occurred_on < ${end}`;
const spendRows = (start: string, end: string) => sql`${counted(start, end)} AND t.type IN ('EXPENSE', 'REFUND')`;
// EXPENSE adds to spending, REFUND takes it away.
const netSpend = sql`sum(CASE WHEN t.type = 'EXPENSE' THEN t.amount_paise ELSE -t.amount_paise END)`;
const expenseCount = sql`sum(CASE WHEN t.type = 'EXPENSE' THEN 1 ELSE 0 END)`;

export function monthFigures(store: Store, month: string): MonthFigures {
  const { start, end } = bounds(month);
  const row = store.db.get<{ income: number; gross: number; refunds: number; investments: number }>(sql`
    SELECT coalesce(sum(CASE WHEN t.type = 'INCOME' THEN t.amount_paise END), 0) AS income,
           coalesce(sum(CASE WHEN t.type = 'EXPENSE' THEN t.amount_paise END), 0) AS gross,
           coalesce(sum(CASE WHEN t.type = 'REFUND' THEN t.amount_paise END), 0) AS refunds,
           coalesce(sum(CASE WHEN t.type = 'INVESTMENT' THEN t.amount_paise END), 0) AS investments
      FROM transactions t
     WHERE ${counted(start, end)}
  `);
  if (!row) return EMPTY_FIGURES;
  return {
    income: Number(row.income),
    expenseGross: Number(row.gross),
    refunds: Number(row.refunds),
    investments: Number(row.investments),
  };
}

export function monthSummaryFigures(store: Store, month: string): Summary {
  return summarize(monthFigures(store, month));
}

export interface CategorySpend {
  categoryId: string | null;
  name: string;
  color: string | null;
  icon: string | null;
  amountPaise: number;
  count: number;
  shareBps: number | null;
}

/** Net spending per category between two dates (both inclusive), largest first. */
export function categorySpend(store: Store, from: string, to: string): CategorySpend[] {
  const end = addDays(to, 1);
  const rows = store.db.all<{ id: string | null; name: string | null; color: string | null; icon: string | null; amount: number; n: number }>(sql`
    SELECT t.category_id AS id, c.name, c.color, c.icon, ${netSpend} AS amount, ${expenseCount} AS n
      FROM transactions t
      LEFT JOIN categories c ON c.id = t.category_id
     WHERE ${spendRows(from, end)}
     GROUP BY t.category_id
  `);
  const total = rows.reduce((sum, r) => sum + Number(r.amount), 0);
  return rows
    .map((r) => ({
      categoryId: r.id,
      name: r.name ?? UNCATEGORISED,
      color: r.color,
      icon: r.icon,
      amountPaise: Number(r.amount),
      count: Number(r.n),
      shareBps: shareBps(Number(r.amount), total),
    }))
    .sort(byAmountThenName);
}

export interface MethodSpend {
  paymentMethod: string;
  amountPaise: number;
  count: number;
  shareBps: number | null;
}

export function paymentMethodSpend(store: Store, month: string): MethodSpend[] {
  const { start, end } = bounds(month);
  const rows = store.db.all<{ method: string; amount: number; n: number }>(sql`
    SELECT coalesce(t.payment_method, ${UNKNOWN_PAYMENT_METHOD}) AS method, ${netSpend} AS amount, ${expenseCount} AS n
      FROM transactions t
     WHERE ${spendRows(start, end)}
     GROUP BY 1
  `);
  const total = rows.reduce((sum, r) => sum + Number(r.amount), 0);
  return rows
    .map((r) => ({
      paymentMethod: r.method,
      amountPaise: Number(r.amount),
      count: Number(r.n),
      shareBps: shareBps(Number(r.amount), total),
    }))
    .sort((a, b) => b.amountPaise - a.amountPaise || (a.paymentMethod < b.paymentMethod ? -1 : 1));
}

/** Net spending by the account an expense was paid from (or a refund went back to). */
function spendByAccount(store: Store, start: string, end: string) {
  return store.db.all<{ id: string | null; name: string | null; type: AccountType | null; amount: number; n: number }>(sql`
    SELECT s.account_id AS id, a.name, a.type, sum(s.amount) AS amount, sum(s.is_expense) AS n
      FROM (
        SELECT CASE WHEN t.type = 'EXPENSE' THEN t.from_account_id ELSE t.to_account_id END AS account_id,
               CASE WHEN t.type = 'EXPENSE' THEN t.amount_paise ELSE -t.amount_paise END AS amount,
               CASE WHEN t.type = 'EXPENSE' THEN 1 ELSE 0 END AS is_expense
          FROM transactions t
         WHERE ${spendRows(start, end)}
      ) s
      LEFT JOIN accounts a ON a.id = s.account_id
     GROUP BY s.account_id
  `);
}

export const NO_ACCOUNT = "No account";

export interface AccountSpend {
  accountId: string | null;
  name: string;
  type: AccountType | null;
  amountPaise: number;
  count: number;
  shareBps: number | null;
}

/** Net spending per account for a month, largest first. Imported rows without one: "No account". */
export function accountSpend(store: Store, month: string): AccountSpend[] {
  const { start, end } = bounds(month);
  const rows = spendByAccount(store, start, end);
  const total = rows.reduce((sum, r) => sum + Number(r.amount), 0);
  return rows
    .map((r) => ({
      accountId: r.id,
      name: r.name ?? NO_ACCOUNT,
      type: r.type,
      amountPaise: Number(r.amount),
      count: Number(r.n),
      shareBps: shareBps(Number(r.amount), total),
    }))
    .sort(byAmountThenName);
}

export type TrendPoint = Summary & { month: string };

/**
 * `count` months ending with `last`, oldest first. Zero-filled: a month with nothing recorded
 * still appears, so the chart's x-axis has no gaps. Same shape as the server's TrendPoint.
 */
export function trends(store: Store, last: string, count: number): TrendPoint[] {
  const first = addMonths(last, -(count - 1));
  const start = monthRange(first).start;
  const end = bounds(last).end;
  const rows = store.db.all<{ month: string; income: number; gross: number; refunds: number; investments: number }>(sql`
    SELECT substr(t.occurred_on, 1, 7) AS month,
           coalesce(sum(CASE WHEN t.type = 'INCOME' THEN t.amount_paise END), 0) AS income,
           coalesce(sum(CASE WHEN t.type = 'EXPENSE' THEN t.amount_paise END), 0) AS gross,
           coalesce(sum(CASE WHEN t.type = 'REFUND' THEN t.amount_paise END), 0) AS refunds,
           coalesce(sum(CASE WHEN t.type = 'INVESTMENT' THEN t.amount_paise END), 0) AS investments
      FROM transactions t
     WHERE ${counted(start, end)}
     GROUP BY 1
  `);
  const byMonth = new Map(rows.map((r) => [r.month, r]));
  return Array.from({ length: count }, (_, i) => {
    const month = addMonths(first, i);
    const r = byMonth.get(month);
    const figures: MonthFigures = r
      ? { income: Number(r.income), expenseGross: Number(r.gross), refunds: Number(r.refunds), investments: Number(r.investments) }
      : EMPTY_FIGURES;
    return { month, ...summarize(figures) };
  });
}

/** Days in [start, end) with at least one counted expense. */
function spendDays(store: Store, start: string, end: string): number {
  if (end <= start) return 0;
  const row = store.db.get<{ n: number }>(sql`
    SELECT count(DISTINCT t.occurred_on) AS n FROM transactions t WHERE ${counted(start, end)} AND t.type = 'EXPENSE'
  `);
  return Number(row?.n ?? 0);
}

export interface Balance {
  id: string;
  name: string;
  type: AccountType;
  isArchived: boolean;
  /** Opening balance plus every posted movement since the opening date. Negative = owed. */
  balancePaise: number;
}

/**
 * Balance of every live account (archived ones included) as of a date, or now when `asOf` is
 * null: the opening balance plus the account's ledger deltas (-amount when money leaves,
 * +amount when it arrives) for posted rows dated on or after `opening_balance_on`.
 * Mirrors the server's BALANCES_SQL over the `ledger_entries` view.
 */
export function balances(store: Store, asOf: string | null = null): Balance[] {
  const until = asOf ? sql`AND t.occurred_on <= ${asOf}` : sql``;
  const rows = store.db.all<{ id: string; name: string; type: AccountType; archived: number; balance: number }>(sql`
    SELECT a.id, a.name, a.type, a.is_archived AS archived,
      a.opening_balance_paise + coalesce(sum(
        CASE WHEN t.from_account_id = a.id THEN -t.amount_paise ELSE t.amount_paise END
      ), 0) AS balance
    FROM accounts a
    LEFT JOIN transactions t
      ON (t.from_account_id = a.id OR t.to_account_id = a.id)
      AND t.deleted_at IS NULL
      AND t.status = 'POSTED'
      AND (a.opening_balance_on IS NULL OR t.occurred_on >= a.opening_balance_on)
      ${until}
    WHERE a.deleted_at IS NULL
    GROUP BY a.id
    ORDER BY a.sort_order, a.name
  `);
  return rows.map((r) => ({
    id: r.id,
    name: r.name,
    type: r.type,
    isArchived: Boolean(r.archived),
    balancePaise: Number(r.balance),
  }));
}

export interface CashSummary {
  withdrawals_paise: number;
  spending_paise: number;
  /** Month-end balance of the cash accounts. */
  remaining_paise: number;
}

export function cashSummary(store: Store, month: string): CashSummary {
  const { start, end } = bounds(month);
  const withdrawals = store.db.get<{ total: number }>(sql`
    SELECT coalesce(sum(t.amount_paise), 0) AS total
      FROM transactions t
      JOIN accounts f ON f.id = t.from_account_id
      JOIN accounts d ON d.id = t.to_account_id
     WHERE ${counted(start, end)} AND t.type = 'TRANSFER' AND f.type = 'BANK' AND d.type = 'CASH'
  `);
  return {
    withdrawals_paise: Number(withdrawals?.total ?? 0),
    spending_paise: spendByAccount(store, start, end)
      .filter((r) => r.type === "CASH")
      .reduce((sum, r) => sum + Number(r.amount), 0),
    remaining_paise: balances(store, monthRange(month).end)
      .filter((b) => b.type === "CASH")
      .reduce((sum, b) => sum + b.balancePaise, 0),
  };
}

export interface CardSummary {
  spending_paise: number;
  bill_payments_paise: number;
  /** What you owe across cards at month end. */
  outstanding_paise: number;
}

export function cardSummary(store: Store, month: string): CardSummary {
  const { start, end } = bounds(month);
  const paid = store.db.get<{ total: number }>(sql`
    SELECT coalesce(sum(t.amount_paise), 0) AS total
      FROM transactions t
      JOIN accounts d ON d.id = t.to_account_id
     WHERE ${counted(start, end)} AND t.type = 'TRANSFER' AND d.type = 'CREDIT_CARD'
  `);
  const cards = balances(store, monthRange(month).end).filter((b) => b.type === "CREDIT_CARD");
  return {
    spending_paise: spendByAccount(store, start, end)
      .filter((r) => r.type === "CREDIT_CARD")
      .reduce((sum, r) => sum + Number(r.amount), 0),
    bill_payments_paise: Number(paid?.total ?? 0),
    outstanding_paise: cards.reduce((sum, c) => sum + (c.balancePaise < 0 ? -c.balancePaise : 0), 0),
  };
}

// ---- the monthly report ----------------------------------------------------------------------

export type MonthlyReport = components["schemas"]["MonthlyReportOut"];

const TOP_CATEGORIES = 5;

/** Days of `month` that have started by `today` (0 for a future month). */
export function elapsedDays(month: string, today: string): number {
  const { start, end } = monthRange(month);
  if (today < start) return 0;
  if (today > end) return Number(end.slice(8, 10));
  return Number(today.slice(8, 10));
}

const hasActivity = (f: MonthFigures) => f.income !== 0 || f.expenseGross !== 0 || f.refunds !== 0 || f.investments !== 0;

const changeOut = (current: number, previous: number) => {
  const c = change(current, previous);
  return { current_paise: current, previous_paise: previous, delta_paise: c.delta, pct_bps: c.pctBps };
};

/**
 * The monthly report from the phone's own data, in the server's MonthlyReportOut shape, so one
 * screen renders either. Mirrors backend/app/modules/reports/service.py.
 */
export function monthReport(store: Store, month: string, today: string): MonthlyReport {
  const previousMonth = addMonths(month, -1);
  const figures = monthFigures(store, month);
  const previous = monthFigures(store, previousMonth);
  const { start, end } = monthRange(month);
  const categories = categorySpend(store, start, end);
  const prevRange = monthRange(previousMonth);
  const previousCategories = categorySpend(store, prevRange.start, prevRange.end);
  const cash = cashSummary(store, month);
  const cards = cardSummary(store, month);
  const hasPrevious = hasActivity(previous);
  const daysCounted = elapsedDays(month, today);
  const spentOn = spendDays(store, start, addDays(start, daysCounted));
  const amounts = (list: CategorySpend[]): CategoryAmount[] =>
    list.map((c) => ({ key: c.categoryId ?? "", name: c.name, amount_paise: c.amountPaise }));
  const insights = buildInsights({
    month_name: monthName(month),
    figures,
    previous,
    has_previous: hasPrevious,
    categories: amounts(categories),
    previous_categories: amounts(previousCategories),
    cash_withdrawn_paise: cash.withdrawals_paise,
    cash_spent_paise: cash.spending_paise,
    card_spending_paise: cards.spending_paise,
    previous_card_spending_paise: hasPrevious ? cardSummary(store, previousMonth).spending_paise : 0,
    days_counted: daysCounted,
    days_without_spending: daysCounted - spentOn,
  });
  const summary = summarize(figures);
  const before = summarize(previous);
  const activeIds = new Set(store.categories().map((c) => c.id));
  return {
    month,
    title: monthLabel(month),
    is_partial: daysCounted < Number(end.slice(8, 10)),
    days_counted: daysCounted,
    summary: { month, ...summary },
    top_categories: categories
      .filter((c) => c.amountPaise > 0)
      .slice(0, TOP_CATEGORIES)
      .map((c) => ({
        category_id: c.categoryId,
        name: c.name,
        color: c.color,
        icon: c.icon,
        is_active: c.categoryId ? activeIds.has(c.categoryId) : true,
        amount_paise: c.amountPaise,
        count: c.count,
        share_bps: c.shareBps,
      })),
    payment_methods: paymentMethodSpend(store, month).map((m) => ({
      payment_method: m.paymentMethod as "UPI" | "CARD" | "CASH" | "UNKNOWN",
      amount_paise: m.amountPaise,
      count: m.count,
      share_bps: m.shareBps,
    })),
    cash,
    credit_cards: cards,
    changes: {
      previous_month: previousMonth,
      income: changeOut(summary.income_paise, before.income_paise),
      expenses: changeOut(summary.expenses_paise, before.expenses_paise),
      investments: changeOut(summary.investments_paise, before.investments_paise),
      savings: changeOut(summary.savings_paise, before.savings_paise),
      savings_rate: {
        current_bps: summary.savings_rate_bps,
        previous_bps: before.savings_rate_bps,
        delta_bps: summary.savings_rate_bps === null || before.savings_rate_bps === null ? null : summary.savings_rate_bps - before.savings_rate_bps,
      },
    },
    insights,
  };
}

/** True when the month has nothing recorded, for the empty state. */
export function isEmptyMonth(store: Store, month: string): boolean {
  return !hasActivity(monthFigures(store, month)) && cashSummary(store, month).withdrawals_paise === 0;
}

